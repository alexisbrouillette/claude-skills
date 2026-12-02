// Pi Session UI — Native Herdr-app GPUI mod that tails the live Pi JSONL session
// and renders turns as rich GUI cards:
// - Rendered Markdown (headings, lists, tables, links) via TextView.markdown().selectable(true)
// - Syntax-highlighted code blocks with 1-click Copy button (EditorState / fallback + cx.write_to_clipboard)
// - Collapsible tool call & result pills (with error highlight, line counts, args & output)
// - Instant search box + role/tagged filter chips
// - Inline turn tag badges + local/Pi-synced tags
// - Click-to-jump turn outline sidebar (ScrollHandle.scroll_to_item)
// - Bottom prompt bar sending directly to the live Pi terminal via `hc(["send", term, text])`

import { View, div } from "gpui-kit";
import {
  v_flex,
  h_flex,
  ScrollHandle,
  InputState,
  Input,
  TextView,
  Editor,
  EditorState,
} from "gpui-base";
import {
  appHome,
  agents,
  checking,
  closeOverlay,
  exec,
  focused,
  hc,
  home,
  nextCommand,
  panes,
  props,
  run,
  settings,
  spaces,
  theme,
  watchFolder,
} from "herdr";

const stopMouseDown = (_e, cx) => cx.stop_propagation();

const LANG_MAP = {
  py: "python",
  python: "python",
  ts: "js",
  tsx: "js",
  typescript: "js",
  js: "js",
  jsx: "js",
  javascript: "js",
  sh: "bash",
  bash: "bash",
  zsh: "bash",
  rs: "rust",
  rust: "rust",
  json: "json",
  yaml: "yaml",
  yml: "yaml",
  toml: "yaml",
  md: "markdown",
  markdown: "markdown",
  c: "c",
  cpp: "cpp",
  html: "html",
  css: "css",
  sql: "sql",
};

function fmtTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return [d.getHours(), d.getMinutes(), d.getSeconds()]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
}

function shortCwd(cwd) {
  if (!cwd) return "";
  const h = home();
  return cwd === h ? "~" : cwd.startsWith(h + "/") ? "~" + cwd.slice(h.length) : cwd;
}

function truncateText(s, max = 56) {
  const flat = String(s || "").replace(/\s+/g, " ").trim();
  return flat.length > max ? flat.slice(0, max - 1) + "…" : flat;
}

export default class PiSessionUI extends View {
  init(_props, cx) {
    this.session = null;
    this.turns = [];
    this.error = null;
    this.loading = false;
    this.lastMtime = 0;
    this.lastSize = 0;
    this.watchedDir = null;
    this.explicitFile = props()?.file || null;
    this.explicitCwd = props()?.cwd || null;
    this.pinned = Boolean(props()?.pinned);
    this.maxTurns = props()?.maxTurns || 40;

    // UI state
    this.query = "";
    this.filterRole = "all"; // "all" | "user" | "assistant" | "tagged" | "tools"
    this.showOutline = true;
    this.expandedTools = new Set();
    this.expandedThinking = new Set();
    this.expandedCodeEditors = new Map(); // key -> EditorState (created on demand & released on cleanup)
    this.copiedKey = null;
    this.sending = false;
    this.statusNotice = null;
    this.selectedPiTerminal = props()?.terminal || null;

    // Scroll & inputs
    this.scroll = ScrollHandle.new();
    this.searchInput = InputState.new({ placeholder: "Search turns, code, tools, tags…" });
    this.searchInput.on("change", (_e, cx) => {
      this.query = this.searchInput.value().trim().toLowerCase();
      cx.notify();
    });

    this.promptText = "";
    this.promptInput = InputState.new({ placeholder: "Send message or /command to Pi… (Enter to send)" });
    this.promptInput.on("change", (_e, cx) => {
      this.promptText = this.promptInput.value();
      cx.notify();
    });
    this.promptInput.on("submit", (_e, cx) => {
      this.sendPrompt(cx);
    });

    // Do not run subprocesses during `herdr-app check`
    if (checking()) return;

    this.poll(cx);
    cx.timer.every(1500, (cx) => this.poll(cx));

    cx.spawn(async (cx) => {
      for (;;) {
        const cmd = await nextCommand();
        if (cmd === "focus") {
          this.promptInput.focus();
          cx.notify();
        } else if (cmd === "search") {
          this.searchInput.focus();
          cx.notify();
        } else if (cmd === "refresh") {
          this.lastMtime = 0;
          this.poll(cx);
        }
      }
    });
  }

  async close() {
    for (const ed of this.expandedCodeEditors.values()) {
      try {
        ed.release();
      } catch {
        // ignore
      }
    }
    this.expandedCodeEditors.clear();
  }

  helperScriptPath() {
    if (props()?.helper) return props().helper;
    return `${appHome()}/mods/pi-session-mod/tail_session.py`;
  }

  activePiTarget() {
    // 1. Explicit selection
    const allAgents = agents();
    if (this.selectedPiTerminal) {
      const found = allAgents.find((a) => a.address === this.selectedPiTerminal);
      if (found) return found;
    }
    // 2. Focused pane if it's Pi
    const f = focused();
    if (f?.terminal) {
      const focusedAgent = allAgents.find((a) => a.address === f.terminal && a.app === "pi");
      if (focusedAgent) return focusedAgent;
    }
    // 3. Pi agent in active space
    const activeSpace = spaces().find((s) => s.active);
    if (activeSpace) {
      const inSpace = allAgents.find((a) => a.space === activeSpace.id && a.app === "pi");
      if (inSpace) return inSpace;
    }
    // 4. Any live Pi agent
    return allAgents.find((a) => a.app === "pi") || null;
  }

  activeCwd() {
    if (this.explicitCwd) return this.explicitCwd;
    const target = this.activePiTarget();
    if (target) {
      const pane = panes().find((p) => p.pane === target.pane);
      if (pane?.cwd) return pane.cwd;
    }
    const f = focused();
    if (f?.cwd) return f.cwd;
    const sp = spaces().find((s) => s.active);
    return sp?.folder || null;
  }

  openAsPinnedTab(cx) {
    const file = this.explicitFile || this.session?.path || null;
    const cwd = this.session?.cwd || this.activeCwd() || null;
    const label = this.session?.name ? `◆ ${this.session.name}` : "◆ Pi GUI";
    const tabProps = { pinned: true };
    if (file) tabProps.file = file;
    if (cwd) tabProps.cwd = cwd;
    run("tab.new", { name: label, mod: "pi-session-mod", props: tabProps, focus: true });
    // Move the newly created tab to position 1 (pinned left) if not already there
    const ov = props()?.overlay;
    if (ov) closeOverlay(ov);
    this.statusNotice = "Opened as pinned tab";
    cx.notify();
  }

  startWatch(dir, cx) {
    if (!dir || this.watchedDir === dir) return;
    this.watchedDir = dir;
    cx.spawn(async (cx) => {
      try {
        while (this.watchedDir === dir) {
          await watchFolder(dir);
          if (this.watchedDir === dir) this.poll(cx);
        }
      } catch {
        if (this.watchedDir === dir) this.watchedDir = null;
      }
    });
  }

  poll(cx) {
    if (this.loading) return;
    this.loading = true;
    const cwd = this.activeCwd();
    const args = [this.helperScriptPath(), "--max-turns", String(this.maxTurns)];
    if (this.explicitFile) {
      args.push("--file", this.explicitFile);
    } else if (cwd) {
      args.push("--cwd", cwd);
    }

    cx.spawn(async (cx) => {
      try {
        const res = await exec("python3", args, { timeout: 10000 });
        if (res.code !== 0) {
          this.error = (res.stderr || res.stdout || "Failed to read Pi session").trim();
          cx.notify();
          return;
        }
        const doc = JSON.parse(res.stdout || "{}");
        if (doc.error) {
          this.error = doc.error;
          cx.notify();
          return;
        }
        this.error = null;
        if (doc.dir) this.startWatch(doc.dir, cx);

        const changed =
          doc.path !== this.session?.path ||
          doc.mtime !== this.lastMtime ||
          doc.size !== this.lastSize;

        if (changed) {
          const prevLen = this.turns.length;
          this.session = doc;
          this.turns = Array.isArray(doc.turns) ? doc.turns : [];
          this.lastMtime = doc.mtime || 0;
          this.lastSize = doc.size || 0;

          if (this.turns.length > prevLen && !this.query && this.filterRole === "all") {
            this.scroll.scroll_to_item(Math.max(0, this.turns.length - 1));
          }
          cx.notify();
        }
      } catch (e) {
        this.error = String(e);
        cx.notify();
      } finally {
        this.loading = false;
      }
    });
  }

  filteredTurns() {
    const q = this.query;
    const role = this.filterRole;
    return this.turns.filter((turn) => {
      if (role === "user" && turn.role !== "user") return false;
      if (role === "assistant" && turn.role !== "assistant") return false;
      if (role === "tagged" && !turn.label) return false;
      if (role === "tools" && (!turn.tools || turn.tools.length === 0)) return false;

      if (!q) return true;
      const toolStr = (turn.tools || []).map((tl) => `${tl.name} ${tl.argsPreview} ${tl.output}`).join(" ");
      const hay = `#${turn.turn} ${turn.role} ${turn.label || ""} ${turn.text || ""} ${toolStr}`.toLowerCase();
      return q.split(/\s+/).every((term) => hay.includes(term));
    });
  }

  copyWithFlash(key, text, label, cx) {
    cx.write_to_clipboard(text);
    this.copiedKey = key;
    this.statusNotice = `Copied ${label}`;
    cx.notify();
    cx.timer.after(1800, (cx) => {
      if (this.copiedKey === key) this.copiedKey = null;
      if (this.statusNotice === `Copied ${label}`) this.statusNotice = null;
      cx.notify();
    });
  }

  toggleCodeHighlight(key, code, lang, cx) {
    if (this.expandedCodeEditors.has(key)) {
      const ed = this.expandedCodeEditors.get(key);
      try {
        ed.release();
      } catch {
        // ignore
      }
      this.expandedCodeEditors.delete(key);
      cx.notify();
      return;
    }
    const t = theme();
    const mapped = LANG_MAP[String(lang || "").toLowerCase()] || "txt";
    const ed = EditorState.new({
      language: mapped,
      readonly: true,
      line_numbers: true,
      folding: false,
      soft_wrap: true,
      value: code,
      font_family: settings()?.font_family,
      font_size: 12,
      syntax: {
        keyword: t.ansi5,
        string: t.ansi2,
        comment: t.dim,
        function: t.ansi4,
        type: t.ansi3,
        number: t.ansi1,
        constant: t.ansi6,
      },
    });
    this.expandedCodeEditors.set(key, ed);
    cx.notify();
  }

  sendPrompt(cx) {
    const text = this.promptInput.value().trim();
    if (!text || this.sending) return;
    const target = this.activePiTarget();
    if (!target) {
      this.statusNotice = "No live Pi terminal found";
      cx.notify();
      return;
    }

    this.sending = true;
    this.promptInput.set_value("");
    this.promptText = "";
    this.statusNotice = `Sending to ${target.address}…`;
    cx.notify();

    cx.spawn(async (cx) => {
      try {
        const res = await hc(["send", target.address, text]);
        if (res.code === 0) {
          this.statusNotice = `Sent to ${target.address}`;
          this.poll(cx);
        } else {
          this.statusNotice = `Send failed: ${(res.stderr || res.stdout || "error").trim().slice(0, 60)}`;
        }
      } catch (e) {
        this.statusNotice = `Send error: ${String(e).slice(0, 60)}`;
      } finally {
        this.sending = false;
        cx.notify();
        cx.timer.after(2500, (cx) => {
          this.statusNotice = null;
          cx.notify();
        });
      }
    });
  }

  renderCodeBlock(t, turnId, seg, cx) {
    const key = `code-${turnId}-${seg.index}`;
    const isCopied = this.copiedKey === key;
    const editorState = this.expandedCodeEditors.get(key);
    const heightPx = Math.min(340, Math.max(52, (seg.lines || 1) * 18 + 16));

    return v_flex()
      .id(key)
      .rounded(7)
      .overflow_hidden()
      .border_1()
      .border_color(t.border)
      .bg(t.surface)
      .child(
        h_flex()
          .px(10)
          .py(5)
          .gap(8)
          .items_center()
          .bg(t.raised)
          .border_b(1)
          .border_color(t.border)
          .child(
            div()
              .text_size(11)
              .font_semibold()
              .text_color(t.accent)
              .child(`#${seg.index} ${seg.lang || "text"}`),
          )
          .child(
            div()
              .flex_1()
              .text_size(10.5)
              .text_color(t.dim)
              .child(`${seg.lines}L`),
          )
          .child(
            div()
              .id(`${key}-hl`)
              .px(6)
              .py(2)
              .rounded(4)
              .cursor_pointer()
              .text_size(10.5)
              .text_color(editorState ? t.accent : t.muted)
              .bg(editorState ? t.selected : t.surface)
              .hover((s) => s.bg(t.hover).text_color(t.foreground))
              .on_mouse_down("left", stopMouseDown)
              .on_click((_e, cx) => {
                cx.stop_propagation();
                this.toggleCodeHighlight(key, seg.code, seg.lang, cx);
              })
              .child(editorState ? "Plain" : "Syntax"),
          )
          .child(
            div()
              .id(`${key}-copy`)
              .px(7)
              .py(2)
              .rounded(4)
              .cursor_pointer()
              .text_size(10.5)
              .font_medium()
              .text_color(isCopied ? t.done : t.foreground)
              .bg(t.surface)
              .hover((s) => s.bg(t.hover))
              .on_mouse_down("left", stopMouseDown)
              .on_click((_e, cx) => {
                cx.stop_propagation();
                this.copyWithFlash(key, seg.code, `code #${seg.index} (${seg.lang})`, cx);
              })
              .child(isCopied ? "✓ Copied" : "Copy"),
          ),
      )
      .when(Boolean(editorState), (el) =>
        el.child(div().h(heightPx).w_full().child(Editor.new(editorState).size_full())),
      )
      .when(!editorState, (el) =>
        el.child(
          div()
            .px(10)
            .py(8)
            .text_size(12)
            .text_color(t.foreground)
            .child(
              TextView.markdown(`${key}-md`, "```" + (seg.lang || "") + "\n" + seg.code + "\n```")
                .selectable(true),
            ),
        ),
      );
  }

  renderToolPill(t, tool, cx) {
    const key = `tool-${tool.callId}`;
    const open = this.expandedTools.has(key);
    const statusColor = tool.isError ? t.blocked : t.done;

    return v_flex()
      .id(key)
      .rounded(6)
      .border_1()
      .border_color(tool.isError ? t.blocked : t.border)
      .bg(t.raised)
      .overflow_hidden()
      .child(
        h_flex()
          .id(`${key}-hdr`)
          .px(9)
          .py(5)
          .gap(7)
          .items_center()
          .cursor_pointer()
          .hover((s) => s.bg(t.hover))
          .on_mouse_down("left", stopMouseDown)
          .on_click((_e, cx) => {
            cx.stop_propagation();
            if (open) this.expandedTools.delete(key);
            else this.expandedTools.add(key);
            cx.notify();
          })
          .child(div().text_size(10.5).text_color(t.dim).child(open ? "▾" : "▸"))
          .child(div().size(6).rounded(3).bg(statusColor))
          .child(div().text_size(11.5).font_semibold().text_color(t.foreground).child(tool.name))
          .child(
            div()
              .flex_1()
              .min_w(0)
              .truncate()
              .text_size(11)
              .text_color(t.muted)
              .child(tool.argsPreview || ""),
          )
          .child(
            div()
              .flex_none()
              .text_size(10.5)
              .text_color(t.dim)
              .child(`${tool.lineCount || 0}L`),
          ),
      )
      .when(open, (el) =>
        el.child(
          v_flex()
            .px(10)
            .py(8)
            .gap(6)
            .border_t(1)
            .border_color(t.border)
            .bg(t.surface)
            .when(Boolean(tool.argsFull), (inner) =>
              inner.child(
                div()
                  .text_size(11)
                  .text_color(t.muted)
                  .child(`Args: ${tool.argsFull.slice(0, 600)}`),
              ),
            )
            .child(
              h_flex()
                .justify_between()
                .items_center()
                .child(div().text_size(10.5).font_semibold().text_color(t.dim).child("Output"))
                .child(
                  div()
                    .id(`${key}-copy`)
                    .px(6)
                    .py(1)
                    .rounded(4)
                    .cursor_pointer()
                    .text_size(10.5)
                    .text_color(t.muted)
                    .hover((s) => s.bg(t.hover).text_color(t.foreground))
                    .on_mouse_down("left", stopMouseDown)
                    .on_click((_e, cx) => {
                      cx.stop_propagation();
                      this.copyWithFlash(`${key}-out`, tool.output || "", `${tool.name} output`, cx);
                    })
                    .child(this.copiedKey === `${key}-out` ? "✓ Copied" : "Copy output"),
                ),
            )
            .child(
              div()
                .max_h(220)
                .overflow_y_scrollbar()
                .text_size(11.5)
                .text_color(tool.isError ? t.blocked : t.foreground)
                .child(
                  TextView.markdown(
                    `${key}-out-md`,
                    "```text\n" + (tool.output || "(empty)").slice(0, 4000) + "\n```",
                  ).selectable(true),
                ),
            ),
        ),
      );
  }

  renderTurnCard(t, turn, cx) {
    const isUser = turn.role === "user";
    const cardBg = isUser ? t.raised : t.surface;
    const accentColor = isUser ? t.accent : t.done;
    const copyKey = `turn-${turn.id}`;
    const thinkOpen = this.expandedThinking.has(turn.id);

    return v_flex()
      .id(`turn-card-${turn.id}`)
      .rounded(9)
      .border_1()
      .border_color(turn.label ? t.accent : t.border)
      .bg(cardBg)
      .p(11)
      .gap(8)
      .child(
        // Card header: turn number, role badge, model, tag badge, timestamp, copy turn button
        h_flex()
          .gap(7)
          .items_center()
          .child(
            div()
              .px(6)
              .py(1)
              .rounded(4)
              .bg(t.background)
              .text_size(10.5)
              .font_semibold()
              .text_color(accentColor)
              .child(`#${turn.turn} ${isUser ? "USER" : "PI"}`),
          )
          .when(Boolean(turn.model), (el) =>
            el.child(div().text_size(10.5).text_color(t.dim).child(turn.model)),
          )
          .when(Boolean(turn.label), (el) =>
            el.child(
              div()
                .px(6)
                .py(1)
                .rounded(4)
                .bg(t.selected)
                .text_size(10.5)
                .font_semibold()
                .text_color(t.accent)
                .child(`🏷 ${turn.label}`),
            ),
          )
          .child(div().flex_1())
          .when(Boolean(turn.timestamp), (el) =>
            el.child(div().text_size(10.5).text_color(t.dim).child(fmtTime(turn.timestamp))),
          )
          .when(Boolean(turn.text), (el) =>
            el.child(
              div()
                .id(`${copyKey}-copy`)
                .px(6)
                .py(1)
                .rounded(4)
                .cursor_pointer()
                .text_size(10.5)
                .text_color(this.copiedKey === copyKey ? t.done : t.muted)
                .hover((s) => s.bg(t.hover).text_color(t.foreground))
                .on_mouse_down("left", stopMouseDown)
                .on_click((_e, cx) => {
                  cx.stop_propagation();
                  this.copyWithFlash(copyKey, turn.text, `Turn #${turn.turn}`, cx);
                })
                .child(this.copiedKey === copyKey ? "✓" : "Copy"),
            ),
          ),
      )
      // Optional collapsible thinking block
      .when(Boolean(turn.thinking), (el) =>
        el.child(
          v_flex()
            .rounded(6)
            .bg(t.background)
            .px(8)
            .py(4)
            .gap(4)
            .child(
              div()
                .id(`think-${turn.id}`)
                .cursor_pointer()
                .text_size(11)
                .text_color(t.dim)
                .hover((s) => s.text_color(t.muted))
                .on_mouse_down("left", stopMouseDown)
                .on_click((_e, cx) => {
                  cx.stop_propagation();
                  if (thinkOpen) this.expandedThinking.delete(turn.id);
                  else this.expandedThinking.add(turn.id);
                  cx.notify();
                })
                .child(thinkOpen ? "▾ Thinking" : "▸ Thinking (collapsed)"),
            )
            .when(thinkOpen, (inner) =>
              inner.child(
                div()
                  .text_size(11.5)
                  .text_color(t.muted)
                  .child(TextView.markdown(`think-md-${turn.id}`, turn.thinking).selectable(true)),
              ),
            ),
        ),
      )
      // Rendered markdown + code block segments
      .children(
        (turn.segments || []).map((seg, idx) =>
          seg.kind === "code"
            ? this.renderCodeBlock(t, turn.id, seg, cx)
            : div()
                .id(`md-${turn.id}-${idx}`)
                .text_size(13)
                .text_color(t.foreground)
                .child(TextView.markdown(`tv-${turn.id}-${idx}`, seg.text).selectable(true)),
        ),
      )
      // Collapsible tool call/result pills
      .when((turn.tools || []).length > 0, (el) =>
        el.child(
          v_flex()
            .gap(5)
            .children(turn.tools.map((tool) => this.renderToolPill(t, tool, cx))),
        ),
      );
  }

  filterChip(t, id, label) {
    const active = this.filterRole === id;
    return div()
      .id(`flt-${id}`)
      .px(7)
      .py(2)
      .rounded(5)
      .cursor_pointer()
      .text_size(11)
      .font_medium()
      .bg(active ? t.selected : t.raised)
      .text_color(active ? t.accent : t.muted)
      .hover((s) => s.bg(t.hover).text_color(t.foreground))
      .on_mouse_down("left", stopMouseDown)
      .on_click((_e, cx) => {
        cx.stop_propagation();
        this.filterRole = id;
        cx.notify();
      })
      .child(label);
  }

  render(cx) {
    const t = theme();
    const shown = this.filteredTurns();
    const target = this.activePiTarget();
    const overlay = props()?.overlay;
    const sessName = this.session?.name || "Pi Session";
    const sessCwd = shortCwd(this.session?.cwd || this.activeCwd() || "");

    return v_flex()
      .id("pi-session-ui")
      .size_full()
      .min_h(0)
      .bg(t.background)
      .text_color(t.foreground)
      .text_size(12.5)
      // Top header bar
      .child(
        h_flex()
          .h(40)
          .flex_none()
          .px(12)
          .gap(8)
          .items_center()
          .bg(t.chrome)
          .border_b(1)
          .border_color(t.border)
          .child(div().font_semibold().text_size(13).text_color(t.accent).child("◆ Pi UI"))
          .child(div().truncate().max_w(180).font_medium().text_color(t.foreground).child(sessName))
          .child(div().flex_1().min_w(0).truncate().text_size(11).text_color(t.dim).child(sessCwd))
          .when(Boolean(this.session), (el) =>
            el.child(
              div()
                .text_size(11)
                .text_color(t.muted)
                .child(
                  `${shown.length}/${this.session.totalTurns} turns · 🏷 ${this.session.labelsCount} · ⟨/⟩ ${this.session.totalCodeBlocks}`,
                ),
            ),
          )
          .when(Boolean(overlay), (el) =>
            el.child(
              div()
                .id("pi-pin-tab")
                .px(7)
                .py(3)
                .rounded(4)
                .cursor_pointer()
                .text_size(11)
                .font_medium()
                .bg(t.selected)
                .text_color(t.accent)
                .hover((s) => s.bg(t.hover))
                .on_mouse_down("left", stopMouseDown)
                .on_click((_e, cx) => {
                  cx.stop_propagation();
                  this.openAsPinnedTab(cx);
                })
                .child("📌 Pin as Tab"),
            ),
          )
          .when(!overlay, (el) =>
            el.child(
              div()
                .id("pi-follow-live")
                .px(7)
                .py(3)
                .rounded(4)
                .cursor_pointer()
                .text_size(11)
                .bg(this.explicitFile ? t.selected : t.raised)
                .text_color(this.explicitFile ? t.accent : t.muted)
                .hover((s) => s.bg(t.hover))
                .on_mouse_down("left", stopMouseDown)
                .on_click((_e, cx) => {
                  cx.stop_propagation();
                  if (this.explicitFile) {
                    this.explicitFile = null;
                    this.explicitCwd = null;
                    this.lastMtime = 0;
                    this.statusNotice = "Following active Pi session";
                  } else if (this.session?.path) {
                    this.explicitFile = this.session.path;
                    this.statusNotice = "Pinned to this session file";
                  }
                  this.poll(cx);
                  cx.notify();
                })
                .child(this.explicitFile ? "📌 Pinned" : "Auto-follow"),
            ),
          )
          .child(
            div()
              .id("pi-toggle-outline")
              .px(7)
              .py(3)
              .rounded(4)
              .cursor_pointer()
              .text_size(11)
              .bg(this.showOutline ? t.selected : t.raised)
              .text_color(this.showOutline ? t.accent : t.muted)
              .hover((s) => s.bg(t.hover))
              .on_mouse_down("left", stopMouseDown)
              .on_click((_e, cx) => {
                cx.stop_propagation();
                this.showOutline = !this.showOutline;
                cx.notify();
              })
              .child("Outline"),
          )
          .child(
            div()
              .id("pi-refresh")
              .px(7)
              .py(3)
              .rounded(4)
              .cursor_pointer()
              .text_size(11)
              .bg(t.raised)
              .text_color(t.muted)
              .hover((s) => s.bg(t.hover).text_color(t.foreground))
              .on_mouse_down("left", stopMouseDown)
              .on_click((_e, cx) => {
                cx.stop_propagation();
                this.lastMtime = 0;
                this.poll(cx);
              })
              .child("↻"),
          )
          .when(Boolean(overlay), (el) =>
            el.child(
              div()
                .id("pi-close")
                .px(6)
                .py(2)
                .rounded(4)
                .cursor_pointer()
                .text_color(t.dim)
                .hover((s) => s.bg(t.hover).text_color(t.foreground))
                .on_mouse_down("left", stopMouseDown)
                .on_click((_e, cx) => {
                  cx.stop_propagation();
                  closeOverlay(overlay);
                })
                .child("✕"),
            ),
          ),
      )
      // Search + filter toolbar
      .child(
        h_flex()
          .flex_none()
          .px(12)
          .py(7)
          .gap(8)
          .items_center()
          .border_b(1)
          .border_color(t.border)
          .bg(t.surface)
          .child(
            div()
              .flex_1()
              .h(27)
              .px(8)
              .rounded(6)
              .bg(t.input)
              .border_1()
              .border_color(t.border)
              .flex()
              .items_center()
              .child(Input.new(this.searchInput).flex_1().h_full().text_size(12).text_color(t.foreground)),
          )
          .child(this.filterChip(t, "all", "All"))
          .child(this.filterChip(t, "assistant", "Pi"))
          .child(this.filterChip(t, "user", "User"))
          .child(this.filterChip(t, "tools", "Tools"))
          .child(this.filterChip(t, "tagged", "🏷 Tagged")),
      )
      // Main body: optional left turn outline + scrollable card feed
      .child(
        h_flex()
          .flex_1()
          .min_h(0)
          .when(this.showOutline, (el) =>
            el.child(
              v_flex()
                .id("pi-outline")
                .w(195)
                .flex_none()
                .h_full()
                .border_r(1)
                .border_color(t.border)
                .bg(t.chrome)
                .overflow_y_scrollbar()
                .p(6)
                .gap(3)
                .child(
                  div()
                    .px(6)
                    .py(3)
                    .text_size(10.5)
                    .font_semibold()
                    .text_color(t.dim)
                    .child(`TURNS (${shown.length})`),
                )
                .children(
                  shown.map((turn, idx) =>
                    v_flex()
                      .id(`outline-${turn.id}`)
                      .px(7)
                      .py(5)
                      .rounded(5)
                      .cursor_pointer()
                      .hover((s) => s.bg(t.hover))
                      .on_mouse_down("left", stopMouseDown)
                      .on_click((_e, cx) => {
                        cx.stop_propagation();
                        this.scroll.scroll_to_item(idx);
                        cx.notify();
                      })
                      .child(
                        h_flex()
                          .gap(4)
                          .items_center()
                          .child(
                            div()
                              .text_size(10.5)
                              .font_semibold()
                              .text_color(turn.role === "user" ? t.accent : t.done)
                              .child(`#${turn.turn}`),
                          )
                          .when(Boolean(turn.label), (b) =>
                            b.child(
                              div()
                                .truncate()
                                .text_size(10)
                                .text_color(t.accent)
                                .child(`🏷 ${turn.label}`),
                            ),
                          )
                          .when(!turn.label && (turn.tools || []).length > 0, (b) =>
                            b.child(
                              div()
                                .text_size(10)
                                .text_color(t.dim)
                                .child(`⚙${turn.tools.length}`),
                            ),
                          ),
                      )
                      .child(
                        div()
                          .truncate()
                          .text_size(11)
                          .text_color(t.muted)
                          .child(truncateText(turn.text || (turn.tools?.[0]?.name ? `[${turn.tools[0].name}]` : ""), 26)),
                      ),
                  ),
                ),
            ),
          )
          .child(
            v_flex()
              .id("pi-feed")
              .flex_1()
              .min_w(0)
              .h_full()
              .track_scroll(this.scroll)
              .overflow_y_scrollbar()
              .p(12)
              .gap(10)
              .when(Boolean(this.error), (el) =>
                el.child(
                  div()
                    .p(12)
                    .rounded(7)
                    .bg(t.raised)
                    .border_1()
                    .border_color(t.blocked)
                    .text_color(t.blocked)
                    .child(`Error: ${this.error}`),
                ),
              )
              .when(!this.error && shown.length === 0, (el) =>
                el.child(
                  div()
                    .p(16)
                    .text_color(t.dim)
                    .child(
                      this.session
                        ? "No turns match the active search or filter."
                        : "Loading live Pi session…",
                    ),
                ),
              )
              .children(shown.map((turn) => this.renderTurnCard(t, turn, cx))),
          ),
      )
      // Bottom prompt bar (Step 3) -> sends directly to active Pi terminal via `hc send`
      .child(
        v_flex()
          .flex_none()
          .px(12)
          .py(8)
          .gap(5)
          .border_t(1)
          .border_color(t.border)
          .bg(t.chrome)
          .child(
            h_flex()
              .gap(8)
              .items_center()
              .child(
                div()
                  .flex_1()
                  .h(30)
                  .px(9)
                  .rounded(6)
                  .bg(t.input)
                  .border_1()
                  .border_color(t.border)
                  .flex()
                  .items_center()
                  .child(
                    Input.new(this.promptInput)
                      .flex_1()
                      .h_full()
                      .text_size(12.5)
                      .text_color(t.foreground),
                  ),
              )
              .child(
                div()
                  .id("pi-send-btn")
                  .px(12)
                  .h(30)
                  .rounded(6)
                  .flex()
                  .items_center()
                  .cursor_pointer()
                  .bg(this.promptText.trim() && target ? t.solid : t.raised)
                  .text_color(this.promptText.trim() && target ? t.solid_foreground : t.dim)
                  .font_semibold()
                  .text_size(12)
                  .on_mouse_down("left", stopMouseDown)
                  .on_click((_e, cx) => {
                    cx.stop_propagation();
                    this.sendPrompt(cx);
                  })
                  .child(this.sending ? "Sending…" : "Send"),
              ),
          )
          .child(
            h_flex()
              .gap(8)
              .items_center()
              .text_size(10.5)
              .text_color(t.dim)
              .child(
                div().child(
                  target
                    ? `Target: ${target.address} (${target.status}) · ${target.space_name}/${target.tab_name}`
                    : "Target: no live Pi terminal detected",
                ),
              )
              .child(div().flex_1())
              .when(Boolean(this.statusNotice), (el) =>
                el.child(div().text_color(t.accent).child(this.statusNotice)),
              ),
          ),
      );
  }
}
