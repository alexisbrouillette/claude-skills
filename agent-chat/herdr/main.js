// Agent chat: global Herdr window (or split pane) showing a parent (lead) agent,
// its child agents (with pixelated RPG/lab avatar, dynamic task-dependent title,
// one-click space jump, live status, unread count), and a group-chat feed.

import { View, div, svg, image } from "gpui-kit";
import { v_flex, h_flex, ScrollHandle, InputState, Input } from "gpui-base";
import {
  props,
  readTextFile,
  exec,
  home,
  run,
  closeOverlay,
  spaces,
  theme,
  panes,
  watchFolder,
  nextCommand,
} from "herdr";

const ICON = (name) => `mods/agent-chat/${name}.svg`;
const stopMouseDown = (_e, cx) => cx.stop_propagation();

function fmtAgo(seconds) {
  if (seconds == null || Number.isNaN(seconds)) return "—";
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s ago`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m ago`;
}

function clock(ts) {
  if (!ts) return "--:--";
  const d = new Date(ts * 1000);
  return [d.getHours(), d.getMinutes(), d.getSeconds()]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
}

function fmtJobId(rawId, maxLen = 22) {
  const s = String(rawId || "?");
  if (s.length <= maxLen) return s;
  const tailLen = Math.min(9, Math.max(5, Math.floor((maxLen - 1) / 2)));
  const headLen = Math.max(4, maxLen - 1 - tailLen);
  return `${s.slice(0, headLen)}…${s.slice(s.length - tailLen)}`;
}

function parseJsonl(raw) {
  if (!raw) return [];
  const lines = raw.split("\n");
  const out = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    try {
      out.push(JSON.parse(line));
    } catch {
      // ignore partial line mid-write
    }
  }
  return out;
}

export default class AgentChat extends View {
  init(_props, cx) {
    this.rawIndex = null;
    this.rawAgents = null;
    this.rawChat = null;
    this.rawCursors = null;
    this.rawJobs = null;
    this.groups = ["demo"];
    this.chosenGroup = null;
    this.agentsDoc = null;
    this.jobsDoc = null;
    this.jobsCollapsed = false;
    this.messages = [];
    this.cursors = {};
    this.reading = false;

    this.selectedAgent = null;
    this.replyTo = "all";
    this.mentionPickerOpen = false;
    this.limit = 200;
    this.expanded = {};
    this.lastScrolledCount = 0;
    this.lastFilterKey = "";

    this.scroll = ScrollHandle.new();
    this.text = "";
    this.inputFocused = false;
    this.input = InputState.new({ placeholder: "Message the group… (type @ to tag an agent)" });
    this.input.on("change", (_e, cx) => {
      this.text = this.input.value();
      cx.notify();
    });
    this.input.on("submit", (_e, cx) => {
      this.sendUserMessage(this.text, cx);
    });
    this.input.on("focus", (_e, cx) => {
      this.inputFocused = true;
      cx.notify();
    });
    this.input.on("blur", (_e, cx) => {
      this.inputFocused = false;
      cx.notify();
    });

    cx.timer.every(800, (cx) => this.poll(cx));
    cx.timer.every(1000, (cx) => cx.notify());
    this.poll(cx);

    cx.spawn(async (cx) => {
      for (;;) {
        try {
          await watchFolder(`${home()}/.cache/agent-chat`);
          this.poll(cx);
        } catch {
          break;
        }
      }
    });

    cx.spawn(async (cx) => {
      for (;;) {
        const cmd = await nextCommand();
        if (cmd === "focus") {
          this.input.focus();
          cx.notify();
        }
      }
    });
  }

  groupName() {
    const p = props() ?? {};
    return this.chosenGroup || p.group || this.agentsDoc?.group || "demo";
  }

  groupDir() {
    const p = props() ?? {};
    if (!this.chosenGroup && p.dir) return p.dir;
    const g = this.groupName();
    return `${home()}/.cache/agent-chat/${g}`;
  }

  chatScriptPath() {
    return `${home()}/.claude/skills/agent-chat/scripts/chat.py`;
  }

  myPane() {
    const id = this.agentsDoc?.pane ?? props()?.pane;
    return panes().some((p) => p.pane === id) ? id : null;
  }

  poll(cx) {
    if (this.reading) return;
    this.reading = true;
    cx.spawn(async (cx) => {
      try {
        let changed = false;
        const idxTxt = await readTextFile(`${home()}/.cache/agent-chat/index.json`);
        if (idxTxt && idxTxt !== this.rawIndex) {
          this.rawIndex = idxTxt;
          try {
            const idxDoc = JSON.parse(idxTxt);
            if (Array.isArray(idxDoc.groups) && idxDoc.groups.length > 0) {
              this.groups = idxDoc.groups;
            }
            if (!this.chosenGroup && !props()?.group && idxDoc.active) {
              this.chosenGroup = idxDoc.active;
              this.rawAgents = null;
              this.rawChat = null;
              this.rawCursors = null;
              this.rawJobs = null;
              this.jobsDoc = null;
            }
            changed = true;
          } catch {
            // ignore partial write
          }
        }

        const dir = this.groupDir();
        const [agentsTxt, chatTxt, cursorsTxt, jobsTxt] = await Promise.all([
          readTextFile(`${dir}/agents.json`),
          readTextFile(`${dir}/chat.jsonl`),
          readTextFile(`${dir}/cursors.json`),
          readTextFile(`${dir}/jobs.json`),
        ]);
        if (agentsTxt !== this.rawAgents) {
          this.rawAgents = agentsTxt;
          if (agentsTxt != null) {
            try {
              this.agentsDoc = JSON.parse(agentsTxt);
              changed = true;
            } catch {
              // keep last valid snapshot
            }
          }
        }
        if (chatTxt !== this.rawChat) {
          this.rawChat = chatTxt;
          this.messages = parseJsonl(chatTxt);
          changed = true;
        }
        if (cursorsTxt !== this.rawCursors) {
          this.rawCursors = cursorsTxt;
          if (cursorsTxt != null) {
            try {
              this.cursors = JSON.parse(cursorsTxt);
              changed = true;
            } catch {
              // keep last valid cursors
            }
          } else {
            this.cursors = {};
          }
        }
        if (jobsTxt !== this.rawJobs) {
          this.rawJobs = jobsTxt;
          if (jobsTxt != null) {
            try {
              this.jobsDoc = JSON.parse(jobsTxt);
              changed = true;
            } catch {
              // keep last valid jobs snapshot
            }
          } else {
            this.jobsDoc = null;
            changed = true;
          }
        }
        if (changed) cx.notify();
      } finally {
        this.reading = false;
      }
    });
  }

  switchGroup(g, cx) {
    if (g === this.groupName()) return;
    this.chosenGroup = g;
    this.rawAgents = null;
    this.rawChat = null;
    this.rawCursors = null;
    this.rawJobs = null;
    this.jobsDoc = null;
    this.selectedAgent = null;
    this.replyTo = "all";
    this.lastScrolledCount = 0;
    this.poll(cx);
    cx.notify();
  }

  sendUserMessage(rawText, cx) {
    const text = (rawText ?? "").trim();
    if (!text) return;
    const group = this.groupName();
    const target = this.selectedAgent || this.replyTo || "all";
    this.text = "";
    this.mentionPickerOpen = false;
    this.input.set_value("");
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        await exec("python3", [
          this.chatScriptPath(),
          "post",
          group,
          "--from",
          "user",
          "--to",
          target,
          "--text",
          text,
          "--kind",
          "msg",
        ]);
      } catch {
        // ignore if script fails
      }
      this.poll(cx);
    });
  }

  leadName() {
    const agents = this.agentsDoc?.agents ?? {};
    for (const [name, info] of Object.entries(agents)) {
      if (info && info.parent == null) return name;
    }
    return "lead";
  }

  findAgentSpace(agentName) {
    const allSpaces = spaces() ?? [];
    const n = String(agentName || "").toLowerCase();
    return (
      allSpaces.find(
        (s) =>
          s.name?.toLowerCase() === n ||
          s.name?.toLowerCase() === `agy-${n}` ||
          s.name?.toLowerCase().endsWith(`-${n}`) ||
          (n === "lead" && s.name?.toLowerCase() === "snn")
      ) || null
    );
  }

  agentPersona(name, infoOverride = null) {
    const lead = this.leadName();
    const info = infoOverride || this.agentsDoc?.agents?.[name] || {};
    const task = String(info.task || "").toLowerCase();
    const role = String(info.role || "").toLowerCase();
    const n = String(name || "").toLowerCase();
    const combined = `${task} ${role} ${n}`;

    if (n === "user") {
      return { avatar: "avatar-user", title: "Player One" };
    }
    if (n === lead || (info.parent === null && Object.keys(info).length > 0)) {
      if (task.includes("snn") || task.includes("bpc") || task.includes("growth")) {
        return { avatar: "avatar-commander", title: "Grand Spike Tactician" };
      }
      if (task.includes("review") || task.includes("merge")) {
        return { avatar: "avatar-commander", title: "High Code Arbiter" };
      }
      return { avatar: "avatar-commander", title: "Guild Commander" };
    }

    if (
      combined.includes("gradient") ||
      combined.includes("jacobian") ||
      combined.includes("bound") ||
      combined.includes("multi-hop") ||
      combined.includes("theory")
    ) {
      return { avatar: "avatar-scholar", title: "Gradient Geomancer" };
    }
    if (
      combined.includes("citation") ||
      combined.includes("literature") ||
      combined.includes("paper") ||
      combined.includes("research")
    ) {
      return { avatar: "avatar-scholar", title: "Lore Archivist" };
    }

    if (
      combined.includes("grow") ||
      combined.includes("split_k") ||
      combined.includes("rigl") ||
      combined.includes("hopgate") ||
      combined.includes("ablation")
    ) {
      return { avatar: "avatar-alchemist", title: "Synapse Alchemist" };
    }
    if (combined.includes("sanity") || combined.includes("bench") || combined.includes("test")) {
      return { avatar: "avatar-alchemist", title: "Crucible Forger" };
    }
    if (combined.includes("experiment") || combined.includes("train") || combined.includes("run")) {
      return { avatar: "avatar-alchemist", title: "Spike Artificer" };
    }

    if (combined.includes("stall") || combined.includes("rollback") || combined.includes("diagnos")) {
      return { avatar: "avatar-detective", title: "Stall Inquisitor" };
    }
    if (
      combined.includes("bpc") ||
      combined.includes("gap") ||
      combined.includes("screen") ||
      combined.includes("eval") ||
      combined.includes("bottleneck") ||
      combined.includes("audit")
    ) {
      return { avatar: "avatar-detective", title: "BPC Bounty Hunter" };
    }

    if (combined.includes("mod") || combined.includes("ui") || combined.includes("pane") || combined.includes("build")) {
      return { avatar: "avatar-droid", title: "Pixel Mechanist" };
    }

    const fallbackPool = [
      { avatar: "avatar-droid", title: "Silicon Vanguard" },
      { avatar: "avatar-scholar", title: "Arcane Seeker" },
      { avatar: "avatar-alchemist", title: "Flux Alchemist" },
      { avatar: "avatar-detective", title: "Anomaly Sleuth" },
    ];
    let h = 0;
    for (let i = 0; i < n.length; i++) h = (h * 31 + n.charCodeAt(i)) >>> 0;
    return fallbackPool[h % fallbackPool.length];
  }

  agentColor(name, t) {
    if (!name) return t.muted;
    const lead = this.leadName();
    if (name === lead) return t.accent;
    if (name === "user") return t.done;
    const palette = [
      t.ansi6 || t.working,
      t.ansi5 || t.accent,
      t.ansi3 || t.working,
      t.ansi2 || t.done,
      t.ansi4 || t.accent,
      t.ansi1 || t.blocked,
    ];
    let h = 0;
    for (let i = 0; i < name.length; i++) {
      h = (h * 31 + name.charCodeAt(i)) >>> 0;
    }
    return palette[h % palette.length] || t.foreground;
  }

  statusColor(state, t) {
    switch (state) {
      case "working":
        return t.working;
      case "waiting":
        return t.ansi3 || t.accent;
      case "done":
        return t.done;
      case "error":
        return t.blocked;
      case "idle":
      default:
        return t.idle || t.dim;
    }
  }

  computeUnreadCount(agentName) {
    const cursor = Number(this.cursors?.[agentName] ?? 0);
    const slice = this.messages.slice(Math.max(0, cursor));
    let count = 0;
    for (let i = 0; i < slice.length; i++) {
      const m = slice[i];
      if (!m) continue;
      if (m.to === agentName || (m.to === "all" && m.from !== agentName)) {
        count++;
      }
    }
    return count;
  }

  buildAgentTree() {
    const agentsMap = { ...(this.agentsDoc?.agents ?? {}) };
    const lead = this.leadName();
    for (let i = 0; i < this.messages.length; i++) {
      const m = this.messages[i];
      if (m?.from && m.from !== "user" && !agentsMap[m.from]) {
        agentsMap[m.from] = {
          role: "Agent",
          parent: m.from === lead ? null : lead,
          status: "working",
          task: m.text || "",
          model: "",
          updated: m.ts,
        };
      }
    }

    const entries = Object.entries(agentsMap);
    const roots = entries.filter(([, info]) => !info?.parent);
    const childrenByParent = {};
    for (const [name, info] of entries) {
      const p = info?.parent;
      if (p) {
        if (!childrenByParent[p]) childrenByParent[p] = [];
        childrenByParent[p].push([name, info]);
      }
    }

    const ordered = [];
    const visited = new Set();
    const walk = (name, info, depth, isLast) => {
      if (visited.has(name)) return;
      visited.add(name);
      ordered.push({ name, info: info || {}, depth, isLast });
      const kids = childrenByParent[name] || [];
      for (let i = 0; i < kids.length; i++) {
        walk(kids[i][0], kids[i][1], depth + 1, i === kids.length - 1);
      }
    };

    for (let i = 0; i < roots.length; i++) {
      walk(roots[i][0], roots[i][1], 0, i === roots.length - 1);
    }
    for (const [name, info] of entries) {
      if (!visited.has(name)) {
        walk(name, info, 1, true);
      }
    }
    return ordered;
  }

  renderHeader(t, tree, now) {
    const group = this.groupName();
    const pane = this.myPane();
    const overlay = props()?.overlay;
    const counts = { working: 0, waiting: 0, done: 0, idle: 0, error: 0 };
    let lastTs = 0;

    for (let i = 0; i < tree.length; i++) {
      const st = tree[i].info?.status || "idle";
      counts[st] = (counts[st] || 0) + 1;
      if ((tree[i].info?.updated || 0) > lastTs) {
        lastTs = tree[i].info.updated;
      }
    }
    for (let i = 0; i < this.messages.length; i++) {
      if ((this.messages[i]?.ts || 0) > lastTs) {
        lastTs = this.messages[i].ts;
      }
    }

    const allGroups = Array.from(new Set([group, ...(this.groups || [])]));
    const groupTabs = allGroups.map((g) => {
      const active = g === group;
      return div()
        .id(`grp-tab-${g}`)
        .px(7)
        .py(2)
        .rounded(5)
        .bg(active ? t.selected : t.raised)
        .border(1)
        .border_color(active ? t.accent : t.border)
        .font_semibold()
        .text_size(11.5)
        .text_color(active ? t.accent : t.muted)
        .cursor_pointer()
        .hover((s) => s.bg(t.hover).text_color(t.foreground))
        .on_mouse_down("left", stopMouseDown)
        .on_click((_e, cx) => this.switchGroup(g, cx))
        .child(`#${g}`);
    });

    const stateBadges = Object.entries(counts)
      .filter(([, c]) => c > 0)
      .map(([st, c]) => {
        const col = this.statusColor(st, t);
        return h_flex()
          .id(`hdr-st-${st}`)
          .gap(4)
          .px(5)
          .py(1)
          .rounded(4)
          .bg(t.raised)
          .items_center()
          .child(div().size(6).rounded(3).bg(col))
          .child(div().text_size(10.5).text_color(t.foreground).child(`${c} ${st}`));
      });

    // Note: when rendered as a floating window (overlay), not stopping mouse_down on hdr-bar
    // makes the header bar the drag handle so the user can move the window anywhere on screen!
    return h_flex()
      .id("hdr-bar")
      .flex_none()
      .px(12)
      .py(7)
      .gap(6)
      .items_center()
      .bg(t.chrome)
      .border_b(1)
      .border_color(t.border)
      .child(image(ICON("avatar-commander")).w(18).h(18).rounded(3).flex_none())
      .children(groupTabs)
      .child(div().text_size(11).text_color(t.muted).child(`${tree.length} members`))
      .children(stateBadges)
      .child(div().flex_1())
      .child(
        div()
          .flex_none()
          .text_size(10.5)
          .text_color(t.dim)
          .child(lastTs > 0 ? `${fmtAgo(now - lastTs)}` : "")
      )
      .when(Boolean(pane) && !overlay, (e) =>
        e.child(
          div()
            .id("popout-window-btn")
            .flex_none()
            .px(6)
            .py(2)
            .rounded(4)
            .bg(t.raised)
            .border(1)
            .border_color(t.border)
            .text_size(10.5)
            .text_color(t.accent)
            .cursor_pointer()
            .hover((s) => s.bg(t.hover))
            .on_mouse_down("left", stopMouseDown)
            .on_click((_e, cx) => {
              cx.stop_propagation();
              run("pane.close", { pane });
              run("mod.open", { name: "agent-chat" });
            })
            .child("⧉ Float (all spaces)")
        )
      )
      .child(
        div()
          .id("close-pane")
          .flex_none()
          .p(3)
          .rounded(4)
          .text_color(t.dim)
          .cursor_pointer()
          .hover((s) => s.bg(t.hover).text_color(t.foreground))
          .on_mouse_down("left", stopMouseDown)
          .on_click((_e, cx) => {
            cx.stop_propagation();
            if (overlay) closeOverlay(overlay);
            else if (pane) run("pane.close", { pane });
            else run("layout.hide", { id: "agent-chat" });
          })
          .child(svg(ICON("x")).size(14))
      );
  }

  renderAgentTree(t, tree, now) {
    return v_flex()
      .id("agent-tree-section")
      .on_mouse_down("left", stopMouseDown)
      .flex_none()
      .max_h(182)
      .overflow_y_scrollbar()
      .px(10)
      .py(5)
      .gap(3)
      .bg(t.surface)
      .border_b(1)
      .border_color(t.border)
      .child(
        h_flex()
          .px(2)
          .pb(1)
          .items_center()
          .justify_between()
          .child(
            div()
              .text_size(10.5)
              .font_semibold()
              .text_color(t.dim)
              .child("PARTY ROSTER & ACTIVE QUESTS (click member to filter chat · ↗ to open space)")
          )
          .when(Boolean(this.selectedAgent), (el) =>
            el.child(
              div()
                .id("clear-filter-btn")
                .px(6)
                .py(1)
                .rounded(4)
                .bg(t.selected)
                .text_size(11)
                .text_color(t.accent)
                .cursor_pointer()
                .hover((s) => s.bg(t.hover))
                .on_click((_e, cx) => {
                  this.selectedAgent = null;
                  this.replyTo = "all";
                  cx.notify();
                })
                .child(`Showing: @${this.selectedAgent} ×`)
            )
          )
      )
      .children(
        tree.map(({ name, info, depth, isLast }) => {
          const st = info.status || "idle";
          const stCol = this.statusColor(st, t);
          const nameCol = this.agentColor(name, t);
          const persona = this.agentPersona(name, info);
          const selected = this.selectedAgent === name;
          const unread = this.computeUnreadCount(name);
          const updAgo = info.updated ? fmtAgo(now - info.updated) : "—";
          const prefix = depth === 0 ? "👑" : isLast ? "└─" : "├─";
          const linkedSpace = this.findAgentSpace(name);

          return h_flex()
            .id(`ag-row-${name}`)
            .px(6)
            .py(3)
            .pl(6 + depth * 16)
            .gap(6)
            .rounded(6)
            .items_center()
            .cursor_pointer()
            .border(1)
            .border_color(selected ? t.accent : t.border)
            .bg(selected ? t.selected : t.background)
            .hover((s) => s.bg(selected ? t.selected : t.hover))
            .on_click((_e, cx) => {
              if (this.selectedAgent === name) {
                this.selectedAgent = null;
                this.replyTo = "all";
              } else {
                this.selectedAgent = name;
                this.replyTo = name;
              }
              cx.notify();
            })
            .child(div().flex_none().text_size(11).text_color(t.dim).child(prefix))
            .child(
              div()
                .flex_none()
                .p(1)
                .rounded(4)
                .border(1)
                .border_color(nameCol)
                .bg(t.raised)
                .child(image(ICON(persona.avatar)).w(18).h(18).rounded(3).flex_none())
            )
            .child(
              st === "working"
                ? svg(ICON("spinner")).size(11).flex_none().text_color(stCol).spin(900)
                : div().size(7).flex_none().rounded(4).bg(stCol)
            )
            .child(
              div()
                .flex_none()
                .font_semibold()
                .text_size(12)
                .text_color(nameCol)
                .child(name)
            )
            .child(
              div()
                .flex_none()
                .px(5)
                .py(1)
                .rounded(4)
                .bg(t.raised)
                .text_size(10.5)
                .font_semibold()
                .text_color(t.muted)
                .child(`«${persona.title}»`)
            )
            .child(
              div()
                .flex_1()
                .min_w(0)
                .truncate()
                .text_size(11.5)
                .text_color(t.foreground)
                .child(info.task ? `— ${info.task}` : info.role || "")
            )
            .when(Boolean(linkedSpace), (el) =>
              el.child(
                div()
                  .id(`goto-space-${name}`)
                  .flex_none()
                  .px(5)
                  .py(1)
                  .rounded(4)
                  .bg(linkedSpace.active ? t.selected : t.raised)
                  .border(1)
                  .border_color(linkedSpace.active ? t.accent : t.border)
                  .text_size(10)
                  .text_color(linkedSpace.active ? t.accent : t.muted)
                  .hover((s) => s.bg(t.hover).text_color(t.foreground))
                  .on_click((_e, cx) => {
                    cx.stop_propagation();
                    run("space.select", { id: linkedSpace.id });
                  })
                  .child(`↗ ${linkedSpace.name}`)
              )
            )
            .child(div().flex_none().text_size(10).text_color(t.dim).child(updAgo))
            .child(
              div()
                .flex_none()
                .px(5)
                .py(1)
                .rounded(8)
                .bg(unread > 0 ? t.accent : t.raised)
                .text_size(10)
                .font_semibold()
                .text_color(unread > 0 ? t.accent_foreground : t.dim)
                .child(`${unread}`)
            );
        })
      );
  }

  whereChipColor(whereStr, t) {
    const w = String(whereStr || "").toLowerCase();
    if (w.includes("gpu")) return t.accent;
    if (w.includes("cpu") || w.includes("sbatch")) return t.ansi3 || t.working;
    if (w.includes("local")) return t.ansi6 || t.done;
    return t.muted;
  }

  renderWhereChip(t, whereStr) {
    const label = String(whereStr || "unknown");
    const col = this.whereChipColor(label, t);
    return div()
      .flex_none()
      .px(5)
      .py(1)
      .rounded(4)
      .bg(t.raised)
      .border(1)
      .border_color(col)
      .text_size(10)
      .font_semibold()
      .text_color(col)
      .child(label);
  }

  renderJobsSection(t, now) {
    const doc = this.jobsDoc;
    const updated = Number(doc?.updated || 0);
    const hasUpdated = Boolean(doc && updated > 0);
    const ageSec = hasUpdated ? Math.max(0, Math.floor(now - updated)) : null;
    const isStale = !doc || !hasUpdated || ageSec > 90;
    const staleLabel = hasUpdated ? `queue feed stale (${ageSec}s)` : "queue feed stale (--s)";

    const jobsList = Array.isArray(doc?.jobs) ? doc.jobs : [];
    const running = jobsList.filter((j) => j && j.state === "running");
    const queued = jobsList.filter((j) => j && (j.state === "queued" || j.state === "pending"));
    const doneFailed = jobsList
      .filter((j) => j && (j.state === "done" || j.state === "failed"))
      .slice(0, 6);
    const gpuJob = doc?.gpu_job ? String(doc.gpu_job) : "—";
    const headerTitle = `Jobs — GPU ${gpuJob} · ${running.length} running · ${queued.length} queued`;

    const headerBar = h_flex()
      .id("jobs-header-toggle")
      .px(2)
      .py(1)
      .gap(6)
      .items_center()
      .cursor_pointer()
      .rounded(4)
      .hover((s) => s.bg(t.hover))
      .on_click((_e, cx) => {
        this.jobsCollapsed = !this.jobsCollapsed;
        cx.notify();
      })
      .child(
        div()
          .flex_none()
          .font_semibold()
          .text_size(11)
          .text_color(t.accent)
          .child(this.jobsCollapsed ? "▸" : "▾")
      )
      .child(
        div()
          .flex_none()
          .font_semibold()
          .text_size(11)
          .text_color(isStale ? t.dim : t.foreground)
          .child(headerTitle)
      )
      .when(isStale, (el) =>
        el.child(
          div()
            .flex_none()
            .px(5)
            .py(1)
            .rounded(4)
            .bg(t.raised)
            .text_size(10.5)
            .text_color(t.dim)
            .child(staleLabel)
        )
      )
      .child(div().flex_1())
      .when(!isStale && ageSec != null, (el) =>
        el.child(
          div()
            .flex_none()
            .text_size(10)
            .text_color(t.dim)
            .child(`updated ${ageSec}s ago`)
        )
      )
      .child(
        div()
          .flex_none()
          .px(5)
          .py(1)
          .rounded(4)
          .bg(t.raised)
          .border(1)
          .border_color(t.border)
          .text_size(10)
          .text_color(t.muted)
          .child(this.jobsCollapsed ? "Show" : "Hide")
      );

    if (this.jobsCollapsed) {
      return v_flex()
        .id("jobs-section")
        .on_mouse_down("left", stopMouseDown)
        .flex_none()
        .px(10)
        .py(4)
        .bg(t.surface)
        .border_b(1)
        .border_color(t.border)
        .child(headerBar);
    }

    if (isStale) {
      return v_flex()
        .id("jobs-section")
        .on_mouse_down("left", stopMouseDown)
        .flex_none()
        .px(10)
        .py(4)
        .gap(3)
        .bg(t.surface)
        .border_b(1)
        .border_color(t.border)
        .child(headerBar)
        .child(
          div()
            .id("jobs-stale-msg")
            .px(6)
            .py(3)
            .rounded(5)
            .bg(t.background)
            .border(1)
            .border_color(t.border)
            .text_size(11)
            .text_color(t.dim)
            .child(staleLabel)
        );
    }

    const runningRows = running.map((job, idx) => {
      const pct = Math.max(0, Math.min(100, Math.round(Number(job.pct ?? 0))));
      const whereCol = this.whereChipColor(job.where, t);
      const agCol = this.agentColor(job.agent, t);
      const barFillW = pct > 0 ? Math.max(3, Math.round((pct / 100) * 60)) : 0;

      return h_flex()
        .id(`job-run-${idx}-${job.id || idx}`)
        .px(6)
        .py(2)
        .gap(6)
        .rounded(5)
        .items_center()
        .bg(t.background)
        .border(1)
        .border_color(t.border)
        .child(svg(ICON("spinner")).size(11).flex_none().text_color(t.working).spin(900))
        .child(
          div()
            .flex_none()
            .font_semibold()
            .text_size(11)
            .text_color(t.foreground)
            .child(fmtJobId(job.id, 23))
        )
        .child(this.renderWhereChip(t, job.where))
        .child(
          h_flex()
            .flex_none()
            .gap(5)
            .items_center()
            .child(
              div()
                .w(62)
                .h(5)
                .rounded(3)
                .bg(t.raised)
                .border(1)
                .border_color(t.border)
                .overflow_hidden()
                .child(div().h_full().w(barFillW).rounded(2).bg(whereCol))
            )
            .child(
              div()
                .w(28)
                .flex_none()
                .text_right()
                .font_semibold()
                .text_size(10)
                .text_color(t.foreground)
                .child(`${pct}%`)
            )
        )
        .child(
          div()
            .flex_1()
            .min_w(0)
            .truncate()
            .text_size(10.5)
            .text_color(t.muted)
            .child(String(job.note || ""))
        )
        .child(
          div()
            .flex_none()
            .px(5)
            .py(1)
            .rounded(4)
            .bg(t.raised)
            .text_size(10)
            .font_semibold()
            .text_color(agCol)
            .child(`@${job.agent || "?"}`)
        );
    });

    const queuedRows = queued.map((job, idx) => {
      const agCol = this.agentColor(job.agent, t);
      return h_flex()
        .id(`job-q-${idx}-${job.id || idx}`)
        .px(6)
        .py(2)
        .gap(6)
        .rounded(5)
        .items_center()
        .opacity(0.68)
        .bg(t.background)
        .border(1)
        .border_color(t.border)
        .child(
          div()
            .w(20)
            .flex_none()
            .font_semibold()
            .text_size(10)
            .text_color(t.dim)
            .child(`#${idx + 1}`)
        )
        .child(
          div()
            .flex_none()
            .text_size(11)
            .text_color(t.muted)
            .child(fmtJobId(job.id, 23))
        )
        .child(this.renderWhereChip(t, job.where))
        .child(
          div()
            .flex_1()
            .min_w(0)
            .truncate()
            .text_size(10.5)
            .text_color(t.dim)
            .child(String(job.note || "queued"))
        )
        .child(
          div()
            .flex_none()
            .px(5)
            .py(1)
            .rounded(4)
            .bg(t.raised)
            .text_size(10)
            .font_semibold()
            .text_color(agCol)
            .child(`@${job.agent || "?"}`)
        );
    });

    const doneRows = doneFailed.map((job, idx) => {
      const isFailed = job.state === "failed";
      const agCol = this.agentColor(job.agent, t);
      return h_flex()
        .id(`job-done-${idx}-${job.id || idx}`)
        .px(6)
        .py(2)
        .gap(6)
        .rounded(5)
        .items_center()
        .bg(t.background)
        .border(1)
        .border_color(t.border)
        .child(
          svg(ICON(isFailed ? "circle-x" : "circle-check"))
            .size(11)
            .flex_none()
            .text_color(isFailed ? t.blocked : t.done)
        )
        .child(
          div()
            .flex_none()
            .text_size(11)
            .text_color(isFailed ? t.blocked : t.muted)
            .child(fmtJobId(job.id, 23))
        )
        .child(this.renderWhereChip(t, job.where))
        .child(
          div()
            .flex_1()
            .min_w(0)
            .truncate()
            .font_semibold()
            .text_size(10.5)
            .text_color(isFailed ? t.blocked : t.done)
            .child(String(job.note || job.state || ""))
        )
        .child(
          div()
            .flex_none()
            .px(5)
            .py(1)
            .rounded(4)
            .bg(t.raised)
            .text_size(10)
            .font_semibold()
            .text_color(agCol)
            .child(`@${job.agent || "?"}`)
        );
    });

    return v_flex()
      .id("jobs-section")
      .on_mouse_down("left", stopMouseDown)
      .flex_none()
      .px(10)
      .py(4)
      .gap(3)
      .bg(t.surface)
      .border_b(1)
      .border_color(t.border)
      .child(headerBar)
      .child(
        v_flex()
          .id("jobs-list-scroll")
          .max_h(340)
          .overflow_y_scrollbar()
          .gap(2)
          .children(runningRows)
          .children(queuedRows)
          .children(doneRows)
      );
  }

  renderStatusActivity(t, m, idx) {
    const sender = m.from || "?";
    const senderCol = this.agentColor(sender, t);
    const persona = this.agentPersona(sender);
    const isAck = Boolean(m.ack) || String(m.text ?? "").startsWith("⏳");

    if (isAck) {
      return h_flex()
        .id(`msg-${idx}`)
        .flex_none()
        .w_full()
        .px(10)
        .py(5)
        .gap(8)
        .rounded(8)
        .border(1)
        .border_color(t.accent)
        .bg(t.selected)
        .items_center()
        .child(svg(ICON("spinner")).size(13).flex_none().text_color(t.accent).spin(900))
        .child(image(ICON(persona.avatar)).w(16).h(16).rounded(3).flex_none())
        .child(div().flex_none().font_semibold().text_size(11.5).text_color(senderCol).child(sender))
        .child(div().flex_none().text_size(10.5).text_color(t.muted).child(`«${persona.title}»`))
        .child(div().flex_1().min_w(0).truncate().text_size(11.5).text_color(t.foreground).child(String(m.text ?? "")))
        .child(div().flex_none().text_size(10).text_color(t.dim).child(clock(m.ts)));
    }

    return h_flex()
      .id(`msg-${idx}`)
      .flex_none()
      .w_full()
      .px(8)
      .py(2)
      .gap(6)
      .items_center()
      .opacity(0.75)
      .child(div().w(28).flex_none().text_right().text_size(10).text_color(t.dim).child("•"))
      .child(image(ICON(persona.avatar)).w(14).h(14).rounded(3).flex_none())
      .child(div().flex_none().font_semibold().text_size(11).text_color(senderCol).child(sender))
      .child(div().flex_none().text_size(10.5).text_color(t.dim).child(`«${persona.title}»`))
      .child(div().flex_1().min_w(0).truncate().text_size(11).text_color(t.muted).child(String(m.text ?? "")))
      .child(div().flex_none().text_size(10).text_color(t.dim).child(clock(m.ts)));
  }

  renderMessage(t, m, idx, lead, prevSender) {
    const kind = m.kind || "msg";
    if (kind === "status") {
      return this.renderStatusActivity(t, m, idx);
    }

    const sender = m.from || "?";
    const to = m.to || "all";
    const text = String(m.text ?? "");
    const senderCol = this.agentColor(sender, t);
    const toCol = this.agentColor(to, t);
    const senderPersona = this.agentPersona(sender);
    const toPersona = to !== "all" ? this.agentPersona(to) : null;
    const senderStatus = this.agentsDoc?.agents?.[sender]?.status || "working";
    const stCol = this.statusColor(senderStatus, t);

    const isPeerChildMsg =
      to !== "all" &&
      sender !== lead &&
      to !== lead &&
      sender !== "user" &&
      to !== "user";

    const isUserMsg = sender === "user" || Boolean(m.priority);
    const isReplyToUser = to === "user";
    const isAlert = kind === "alert";
    const isResult = kind === "result";
    const isTask = kind === "task";
    const isContinuation =
      prevSender === sender && !isAlert && !isResult && !isPeerChildMsg && !isUserMsg && !isReplyToUser;

    const borderW = isResult || isUserMsg || isReplyToUser ? 2 : 1;
    const borderCol = isUserMsg
      ? t.accent
      : isReplyToUser
      ? t.done
      : isAlert
      ? t.blocked
      : isResult
      ? t.done
      : isTask
      ? t.working
      : isPeerChildMsg
      ? t.accent
      : t.border;
    const bubbleBg =
      isUserMsg || isReplyToUser || isAlert || isResult
        ? t.raised
        : isPeerChildMsg
        ? t.canvas
        : t.surface;

    const msgKey = `${m.ts || idx}-${idx}`;
    const isLong = text.length > 360;
    const isExpanded = Boolean(this.expanded[msgKey]);
    const shownText = isLong && !isExpanded ? `${text.slice(0, 360)}… [click to expand]` : text;

    const avatarCol = isContinuation
      ? div().w(30).flex_none()
      : div()
          .w(30)
          .h(30)
          .flex_none()
          .relative()
          .p(1)
          .rounded(6)
          .border(1)
          .border_color(senderCol)
          .bg(t.raised)
          .child(image(ICON(senderPersona.avatar)).w(26).h(26).rounded(4))
          .child(
            div()
              .absolute()
              .bottom(0)
              .right(0)
              .size(7)
              .rounded(4)
              .border(1)
              .border_color(t.background)
              .bg(stCol)
          );

    const headerRow = h_flex()
      .gap(6)
      .items_center()
      .flex_wrap()
      .child(div().font_semibold().text_size(12.5).text_color(senderCol).child(sender))
      .child(
        div()
          .px(5)
          .py(1)
          .rounded(4)
          .bg(t.raised)
          .text_size(10.5)
          .font_semibold()
          .text_color(t.muted)
          .child(`«${senderPersona.title}»`)
      )
      .when(to !== "all", (el) =>
        el
          .child(
            div()
              .font_semibold()
              .text_size(11.5)
              .text_color(isPeerChildMsg ? t.accent : t.dim)
              .child(isPeerChildMsg ? "↔" : "→")
          )
          .child(
            h_flex()
              .gap(3)
              .px(5)
              .py(1)
              .rounded(4)
              .bg(t.raised)
              .items_center()
              .when(Boolean(toPersona), (e2) =>
                e2.child(image(ICON(toPersona.avatar)).w(13).h(13).rounded(2).flex_none())
              )
              .child(div().font_semibold().text_size(11).text_color(toCol).child(`@${to}`))
          )
      )
      .when(isPeerChildMsg, (el) =>
        el.child(
          div()
            .px(5)
            .py(1)
            .rounded(3)
            .bg(t.raised)
            .text_size(10)
            .text_color(t.accent)
            .child("side-chat ↔")
        )
      )
      .when(isUserMsg, (el) =>
        el.child(
          div()
            .px(6)
            .py(1)
            .rounded(4)
            .bg(t.accent)
            .font_semibold()
            .text_size(10)
            .text_color(t.accent_foreground)
            .child("★ USER PRIORITY")
        )
      )
      .when(isReplyToUser, (el) =>
        el.child(
          div()
            .px(6)
            .py(1)
            .rounded(4)
            .bg(t.done)
            .font_semibold()
            .text_size(10)
            .text_color(t.background)
            .child("⚡ PRIORITY REPLY")
        )
      )
      .when(isAlert, (el) =>
        el.child(
          div()
            .px(6)
            .py(1)
            .rounded(4)
            .bg(t.blocked)
            .font_semibold()
            .text_size(10)
            .text_color(t.background)
            .child("⚠ ALERT")
        )
      )
      .when(isResult, (el) =>
        el.child(
          div()
            .px(6)
            .py(1)
            .rounded(4)
            .bg(t.done)
            .font_semibold()
            .text_size(10)
            .text_color(t.background)
            .child("✓ RESULT")
        )
      )
      .when(isTask, (el) =>
        el.child(
          div()
            .px(5)
            .py(1)
            .rounded(4)
            .bg(t.raised)
            .font_semibold()
            .text_size(10)
            .text_color(t.working)
            .child("QUEST")
        )
      )
      .child(div().text_size(10.5).text_color(t.dim).child(clock(m.ts)));

    const bubble = v_flex()
      .w_full()
      .min_w(0)
      .px(11)
      .py(7)
      .rounded(10)
      .border(borderW)
      .border_color(borderCol)
      .bg(bubbleBg)
      .when(isLong, (el) =>
        el.cursor_pointer().on_click((_e, cx) => {
          this.expanded[msgKey] = !this.expanded[msgKey];
          cx.notify();
        })
      )
      .child(
        div()
          .w_full()
          .min_w(0)
          .whitespace_normal()
          .text_size(13)
          .text_color(isAlert ? t.blocked : isPeerChildMsg ? t.muted : t.foreground)
          .when(isResult, (el) => el.font_semibold())
          .child(shownText)
      );

    return h_flex()
      .id(`msg-${idx}`)
      .flex_none()
      .w_full()
      .min_w(0)
      .when(isPeerChildMsg, (el) => el.pl(18).opacity(0.84))
      .gap(9)
      .items_start()
      .child(avatarCol)
      .child(
        v_flex()
          .flex_1()
          .min_w(0)
          .gap(3)
          .when(!isContinuation, (el) => el.child(headerRow))
          .child(bubble)
      );
  }

  renderChatFeed(t, lead) {
    const filterAgent = this.selectedAgent;
    const filtered = filterAgent
      ? this.messages.filter((m) => m.from === filterAgent || m.to === filterAgent)
      : this.messages;

    const total = filtered.length;
    const hasMore = total > this.limit;
    const visible = hasMore ? filtered.slice(total - this.limit) : filtered;

    const feedChildren = [];
    if (hasMore) {
      const hiddenCount = total - this.limit;
      feedChildren.push(
        h_flex()
          .id("load-more-btn")
          .flex_none()
          .w_full()
          .py(6)
          .px(10)
          .rounded(6)
          .bg(t.raised)
          .border(1)
          .border_color(t.border)
          .items_center()
          .justify_center()
          .cursor_pointer()
          .hover((s) => s.bg(t.hover))
          .on_click((_e, cx) => {
            this.limit += 200;
            cx.notify();
          })
          .child(
            div()
              .text_size(12)
              .font_semibold()
              .text_color(t.accent)
              .child(`↑ Load more (${hiddenCount} older messages · showing last ${this.limit})`)
          )
      );
    }

    let prevSender = null;
    for (let i = 0; i < visible.length; i++) {
      const m = visible[i];
      const isAck = Boolean(m.ack) || (m.kind === "status" && String(m.text ?? "").startsWith("⏳"));
      if (isAck) {
        // Hide temporary ⏳ Acknowledged spinner once that agent has posted a real reply after it
        const answeredLater = visible
          .slice(i + 1)
          .some((later) => later.from === m.from && later.kind !== "status" && !later.ack);
        if (answeredLater) continue;
      }
      feedChildren.push(this.renderMessage(t, m, i, lead, prevSender));
      prevSender = m.kind === "status" ? null : m.from;
    }

    const filterKey = `${filterAgent || "all"}:${this.limit}`;
    if (feedChildren.length > 0 && (total !== this.lastScrolledCount || filterKey !== this.lastFilterKey)) {
      this.lastScrolledCount = total;
      this.lastFilterKey = filterKey;
      this.scroll.scroll_to_item(feedChildren.length - 1);
    }

    if (feedChildren.length === 0) {
      return v_flex()
        .id("chat-empty")
        .on_mouse_down("left", stopMouseDown)
        .flex_1()
        .min_h(0)
        .items_center()
        .justify_center()
        .text_color(t.dim)
        .text_size(13)
        .child(filterAgent ? `No messages for @${filterAgent}` : "No messages in group yet…");
    }

    return v_flex()
      .id("chat-feed")
      .on_mouse_down("left", stopMouseDown)
      .flex_1()
      .min_h(0)
      .w_full()
      .overflow_y_scrollbar()
      .track_scroll(this.scroll)
      .px(12)
      .py(10)
      .gap(8)
      .children(feedChildren);
  }

  getMentionContext(tree) {
    const m = /(?:^|\s)@([A-Za-z0-9_.-]*)$/.exec(this.text || "");
    const fromTyping = Boolean(m);
    const active = fromTyping || this.mentionPickerOpen;
    if (!active) return { active: false, fromTyping: false, query: "", matches: [] };

    const query = fromTyping ? (m[1] || "").toLowerCase() : "";
    const candidates = [
      {
        name: "all",
        title: "Broadcast to entire party",
        role: "Everyone",
        avatar: "avatar-commander",
        status: "working",
      },
      ...tree.map(({ name, info }) => {
        const persona = this.agentPersona(name, info);
        return {
          name,
          title: persona.title,
          role: info?.role || "",
          avatar: persona.avatar,
          status: info?.status || "idle",
        };
      }),
    ];

    const matches = candidates.filter(
      (c) =>
        !query ||
        c.name.toLowerCase().includes(query) ||
                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    