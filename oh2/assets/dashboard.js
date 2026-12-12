(function () {
  "use strict";

  const state = { data: null, currentId: "", tab: "overview", timer: null, livePaused: false, signature: "", updates: {} };
  const NS = "http://www.w3.org/2000/svg";
  const REDACT_FLAGS = false;

  function flagText(flag) {
    const text = String(flag == null ? "" : flag);
    if (!REDACT_FLAGS) return text;
    const match = text.match(/^([A-Za-z]+)\{/);
    return (match ? match[1] : "FLAG") + "{redacted}";
  }

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmt(value, digits) {
    const n = Number(value || 0);
    if (!isFinite(n)) return "0";
    const fixed = digits == null ? (Math.abs(n) >= 10 ? 0 : 1) : digits;
    return n.toFixed(fixed).replace(/\.0$/, "");
  }

  function duration(seconds) {
    const s = Math.max(0, Number(seconds || 0));
    if (s < 60) return fmt(s, 1) + "s";
    const m = Math.floor(s / 60);
    const rest = Math.round(s % 60);
    return m + "m " + rest + "s";
  }

  function runById(id) {
    return (state.data.runs || []).find((run) => run.id === id) || null;
  }

  function current() {
    return runById(state.currentId) || (state.data.runs || [])[0] || null;
  }

  function statusClass(status) {
    if (["complete", "completed"].includes(status)) return "good";
    if (["failed", "blocked", "stopped", "cancelled", "budget_exhausted"].includes(status)) return "bad";
    if (["running", "preparing", "ready", "queued", "paused", "pausing", "stopping", "resuming"].includes(status)) return "warn";
    return "";
  }

  function statusLabel(status) {
    return String(status || "unknown").replace(/_/g, " ");
  }

  function svgEl(name, attrs) {
    const node = document.createElementNS(NS, name);
    Object.keys(attrs || {}).forEach((key) => node.setAttribute(key, attrs[key]));
    return node;
  }

  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function emptyChart(svg, text) {
    if (!svg) return;
    clear(svg);
    svg.setAttribute("viewBox", "0 0 720 230");
    const t = svgEl("text", { x: "360", y: "112", "text-anchor": "middle", "font-size": "13" });
    t.textContent = text || "No rounds yet";
    svg.appendChild(t);
  }

  function niceStep(raw) {
    const value = Math.max(1, Number(raw) || 1);
    const magnitude = Math.pow(10, Math.floor(Math.log10(value)));
    const normalized = value / magnitude;
    let step = 10;
    if (normalized <= 1) step = 1;
    else if (normalized <= 1.5) step = 1.5;
    else if (normalized <= 2) step = 2;
    else if (normalized <= 2.5) step = 2.5;
    else if (normalized <= 3) step = 3;
    else if (normalized <= 5) step = 5;
    return step * magnitude;
  }

  function formatTick(value, unit) {
    if (unit === "time") return duration(value);
    if (unit === "tokens") return value >= 1000 ? fmt(value / 1000, 1) + "k" : fmt(value, 0);
    return fmt(value, 0);
  }

  function chartFrame(svg, opts) {
    const width = 720;
    const height = 230;
    const margin = { top: 18, right: 18, bottom: 34, left: 48 };
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    svg.setAttribute("preserveAspectRatio", "none");
    clear(svg);
    const innerW = width - margin.left - margin.right;
    const innerH = height - margin.top - margin.bottom;
    const requestedMax = Math.max(1, Number(opts.yMax) || 100);
    const step = opts.integer
      ? Math.max(1, Math.ceil(requestedMax / 4))
      : niceStep(requestedMax / 4);
    const yMax = Math.max(requestedMax, step * 4);
    const yMin = opts.yMin || 0;
    for (let i = 0; i <= 4; i++) {
      const y = margin.top + (innerH * i) / 4;
      svg.appendChild(svgEl("line", {
        x1: margin.left, x2: width - margin.right, y1: y, y2: y, class: "gridline"
      }));
      const label = svgEl("text", { x: margin.left - 8, y: y + 4, "text-anchor": "end" });
      label.textContent = formatTick(yMax - step * i, opts.unit);
      svg.appendChild(label);
    }
    svg.appendChild(svgEl("line", {
      x1: margin.left, x2: width - margin.right,
      y1: height - margin.bottom, y2: height - margin.bottom, class: "axis"
    }));
    return { width, height, margin, innerW, innerH, yMax, yMin };
  }

  function xAt(i, count, frame) {
    if (count <= 1) return frame.margin.left + frame.innerW / 2;
    return frame.margin.left + (frame.innerW * i) / (count - 1);
  }

  function yAt(value, frame) {
    const ratio = (Number(value || 0) - frame.yMin) / Math.max(1, frame.yMax - frame.yMin);
    return frame.margin.top + frame.innerH - Math.max(0, Math.min(1, ratio)) * frame.innerH;
  }

  function lineChart(svg, rows, key, opts) {
    if (!svg) return;
    rows = (rows || []).filter((row) => row && row[key] != null);
    if (!rows.length) { emptyChart(svg, opts && opts.empty); return; }
    const frame = chartFrame(svg, opts || {});
    const points = rows.map((row, i) => ({
      x: xAt(i, rows.length, frame),
      y: yAt(row[key], frame),
      value: row[key],
      label: row.k
    }));
    const line = points.map((p) => (p.x).toFixed(1) + "," + (p.y).toFixed(1)).join(" ");
    const area = points.map((p) => p.x.toFixed(1) + "," + p.y.toFixed(1)).join(" ") +
      " " + points[points.length - 1].x.toFixed(1) + "," + (frame.height - frame.margin.bottom) +
      " " + points[0].x.toFixed(1) + "," + (frame.height - frame.margin.bottom);
    const color = (opts && opts.color) || "var(--accent)";
    svg.appendChild(svgEl("polygon", { points: area, fill: color, class: "area" }));
    svg.appendChild(svgEl("polyline", { points: line, stroke: color, class: "series" }));
    points.forEach((p) => {
      const circle = svgEl("circle", { cx: p.x, cy: p.y, r: 4.5, fill: color, class: "point" });
      const title = svgEl("title");
      title.textContent = "k" + p.label + ": " + fmt(p.value, 1);
      circle.appendChild(title);
      svg.appendChild(circle);
      const label = svgEl("text", { x: p.x, y: frame.height - 14, "text-anchor": "middle" });
      label.textContent = "k" + p.label;
      svg.appendChild(label);
    });
    if (opts && opts.label) {
      const lab = svgEl("text", { x: frame.margin.left, y: 12 });
      lab.textContent = opts.label;
      svg.appendChild(lab);
    }
  }

  function barChart(svg, rows, series, opts) {
    if (!svg) return;
    rows = (rows || []).filter(Boolean);
    if (!rows.length) { emptyChart(svg, opts && opts.empty); return; }
    const frame = chartFrame(svg, opts || {});
    const groupW = frame.innerW / Math.max(1, rows.length);
    const barW = Math.max(8, Math.min(34, (groupW * 0.72) / Math.max(1, series.length)));
    rows.forEach((row, i) => {
      const center = frame.margin.left + groupW * (i + 0.5);
      const totalW = barW * series.length + (series.length - 1) * 3;
      let baseY = frame.height - frame.margin.bottom;
      series.forEach((ser, j) => {
        const value = Number(row[ser.key] || 0);
        const height = ((value - frame.yMin) / Math.max(1, frame.yMax - frame.yMin)) * frame.innerH;
        const x = center - totalW / 2 + j * (barW + 3);
        const y = baseY - Math.max(0, height);
        const rect = svgEl("rect", {
          x: x, y: y, width: barW, height: Math.max(0, height),
          fill: ser.color, class: "bar"
        });
        const title = svgEl("title");
        title.textContent = ser.label + " at k" + row.k + ": " + fmt(value, 1);
        rect.appendChild(title);
        svg.appendChild(rect);
        if (opts && opts.stacked) baseY = y;
      });
      const label = svgEl("text", { x: center, y: frame.height - 14, "text-anchor": "middle" });
      label.textContent = "k" + row.k;
      svg.appendChild(label);
    });
  }

  function projectProfile(run) {
    const host = document.getElementById("profileCard");
    if (!host) return;
    const profile = (run && run.profile) || {};
    if (!profile.root) {
      host.innerHTML = '<div class="section-head"><h3>Project profile</h3><p>No project scan for this run. The domain and judge used the explicit request.</p></div>';
      return;
    }
    const chips = [];
    (profile.frameworks || []).forEach((item) => chips.push('<span class="badge">' + esc(item) + "</span>"));
    (profile.languages || []).forEach((item) => chips.push('<span class="badge">' + esc(item) + "</span>"));
    const selected = Object.keys(run.task_titles || {}).map((key) => run.task_titles[key]);
    const goalSource = selected.length ? selected : (profile.suggested_goals || []);
    const goals = goalSource.map((goal) => "<li>" + esc(goal) + "</li>").join("");
    const reasons = (profile.reasons || []).map((reason) => "<li>" + esc(reason) + "</li>").join("");
    const adopted = (run.adoption && run.adoption.paths) || [];
    const adoptedHtml = adopted.length
      ? '<p style="margin:8px 0 4px;color:var(--muted);font-size:12px">Adopted harness paths</p><ul class="note-list">' + adopted.map((item) => "<li><code>" + esc(item) + "</code></li>").join("") + "</ul>"
      : '<p style="margin:8px 0 0;color:var(--muted);font-size:12px">Adoption: not requested for this run.</p>';
    host.innerHTML = '<div class="section-head"><h3>Project profile</h3><p>First evaluation of the directory where the harness started</p></div>' +
      '<div style="display:grid;grid-template-columns:minmax(0,1.2fr) minmax(0,1fr);gap:18px">' +
      '<div><p style="margin:0 0 6px"><strong>' + esc(profile.domain_name || run.domain) + '</strong> <span class="badge good">' + esc(profile.confidence || "explicit") + ' confidence</span></p>' +
      '<p style="margin:0 0 6px;color:var(--muted)">Root: <code>' + esc(profile.root) + '</code></p>' +
      '<p style="margin:0 0 6px;color:var(--muted)">Judge basis: <strong>' + esc(profile.standard_name || run.standard_name || "OWASP") + '</strong></p>' +
      '<p style="margin:0 0 6px;color:var(--muted)">Target: <code>' + esc(profile.target || run.target) + '</code></p>' +
      (run.intent ? '<p style="margin:0 0 6px;color:var(--muted)">User request: <code>' + esc(run.intent) + '</code></p>' : '') +
      (run.goal_hint ? '<p style="margin:0 0 8px;color:var(--muted)">Goal hint: <strong>' + esc(run.goal_hint) + '</strong></p>' : '') +
      '<div style="display:flex;gap:6px;flex-wrap:wrap">' + chips.join("") + '</div></div>' +
      '<div><p style="margin:0 0 4px;color:var(--muted);font-size:12px">' + (selected.length ? "Tasks selected for this run" : "Scan suggestions for this run") + '</p>' +
      '<p style="margin:0 0 6px;color:var(--muted);font-size:12px">Selection: <strong>' + esc(run.selection || "auto") + '</strong> | task count: <strong>' + esc(run.goal_count || goalSource.length) + '</strong></p>' +
      '<ul class="note-list">' + (goals || "<li>No specific goals found, using the domain starter set.</li>") + '</ul>' +
      '<p style="margin:8px 0 4px;color:var(--muted);font-size:12px">Signals</p><ul class="note-list">' + (reasons || "<li>No strong signal, defaulting to a safe web baseline.</li>") + '</ul>' + adoptedHtml + '</div>' +
      '</div>';
  }

  function kpis(run) {
    const host = document.getElementById("kpis");
    if (!host) return;
    const overall = (run && run.overall) || {};
    const tasks = (run && run.tasks) || [];
    const total = overall.tasks_total || tasks.length || 0;
    const achieved = overall.tasks_achieved || 0;
    const running = run && ["running", "preparing"].includes(run.status);
    const prompt = overall.prompt || {};
    const efficiency = overall.efficiency || {};
    const requestedTasks = Number(prompt.requested_tasks || total || 0);
    const requestedFlags = Number(prompt.requested_flags || 0);
    const foundFlags = Number(overall.flag_count_found != null ? overall.flag_count_found : (overall.flag_count || 0));
    const acceptedFlags = Number(overall.flag_count || 0);
    const extraFlags = Number(overall.extra_flag_count != null
      ? overall.extra_flag_count
      : Math.max(0, foundFlags - acceptedFlags));
    const useFlags = requestedFlags > 0;

    const scorecard = overall.scorecard || {};
    const scoreState = overall.score_state || (run && run.status === "running" ? "provisional" : "final");
    const provisional = scoreState === "provisional";
    const cards = [
      {
        cls: "accent",
        label: "Capability score",
        value: provisional ? "pending" : fmt(overall.capability_score != null ? overall.capability_score : scorecard.capability, 1) + "/100",
        sub: provisional ? "Scoring pending until the run finishes" : "Strict nine-dimension matrix"
      },
      {
        cls: "blue",
        label: "Tasks passed",
        value: useFlags
          ? fmt(acceptedFlags, 0) + "/" + fmt(requestedTasks, 0)
          : fmt(prompt.delivered_tasks != null ? prompt.delivered_tasks : achieved, 0) + "/" + fmt(requestedTasks, 0),
        sub: useFlags
          ? fmt(foundFlags, 0) + " found | " + fmt(extraFlags, 0) + " extra"
          : (prompt.task_accuracy != null ? fmt(Number(prompt.task_accuracy) * 100, 0) + "% task accuracy" : "Tasks that crossed their pass bar")
      },
      {
        cls: "",
        label: "Token efficiency",
        value: achieved > 0 ? (efficiency.grade || "n/a") : "n/a",
        sub: fmt(efficiency.tokens_per_achieved_task || 0, 0) + " tokens per accomplished task | " +
          fmt(achieved > 0 ? Number(overall.time_s || 0) / achieved : 0, 1) + "s per accomplished task" +
          ((overall.per_k || []).length
            ? " | per k: " + (overall.per_k || []).map((row) =>
                "k" + row.k + " " + fmt(row.token_efficiency || 0, 0)).join(" ")
            : "")
      },
      {
        cls: "blue",
        label: "New findings",
        value: fmt(foundFlags, 0),
        sub: (overall.per_k || []).map((row) => {
          const extra = Number(row.extra_count || 0);
          return "k" + row.k + " +" + fmt(row.new || 0, 0) + (extra ? " (" + fmt(extra, 0) + " extra)" : "");
        }).join(" | ") || "No k rounds yet"
      }
    ];
    host.innerHTML = cards.map((card) =>
      '<article class="card kpi ' + card.cls + '">' +
        '<div class="label">' + esc(card.label) + '</div>' +
        '<div class="value">' + esc(card.value) + '</div>' +
        '<div class="sub">' + esc(card.sub) + '</div>' +
      '</article>'
    ).join("");
  }

  function promptScorecard(run) {
    const host = document.getElementById("promptScorecard");
    if (!host) return;
    const overall = (run && run.overall) || {};
    const prompt = overall.prompt || {};
    const efficiency = overall.efficiency || {};
    const rows = [
      {
        name: "Tasks / goals",
        requested: prompt.requested_tasks || 0,
        delivered: prompt.delivered_tasks || 0,
        accuracy: prompt.task_accuracy
      },
      {
        name: "Flags",
        requested: prompt.requested_flags || 0,
        delivered: prompt.delivered_flags || 0,
        accuracy: prompt.flag_accuracy
      },
      {
        name: "Reports",
        requested: prompt.requested_reports || 0,
        delivered: prompt.delivered_reports || 0,
        accuracy: prompt.report_accuracy
      }
    ];
    host.innerHTML =
      '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(240px,1fr))">' +
      '<div><p style="margin:0 0 6px;color:var(--muted)">Task / goal hint: <strong>' + esc(prompt.goal || "none") + '</strong></p>' +
      '<table><thead><tr><th>Requested</th><th>Delivered</th><th>Accuracy</th></tr></thead><tbody>' +
      rows.map((row) =>
        "<tr><td>" + esc(row.name) + " " + fmt(row.requested, 0) + "</td><td>" + fmt(row.delivered, 0) +
        "</td><td>" + (row.accuracy == null ? "n/a" : fmt(Number(row.accuracy) * 100, 0) + "%") + "</td></tr>"
      ).join("") +
      "</tbody></table></div>" +
      '<div><p style="margin:0 0 6px;color:var(--muted)">Token efficiency</p>' +
      '<table><thead><tr><th>Metric</th><th>Value</th></tr></thead><tbody>' +
      "<tr><td>Total tokens</td><td>" + fmt(efficiency.total_tokens || 0, 0) + "</td></tr>" +
      "<tr><td>Tokens per passed task</td><td>" + fmt(efficiency.tokens_per_achieved_task || 0, 0) + "</td></tr>" +
      "<tr><td>Tokens per flag</td><td>" + fmt(efficiency.tokens_per_flag || 0, 0) + "</td></tr>" +
      "<tr><td>Score per 1k tokens</td><td>" + fmt(efficiency.score_per_1k_tokens || 0, 2) + "</td></tr>" +
      "<tr><td>Efficiency grade</td><td>" + esc(efficiency.grade || "n/a") + "</td></tr>" +
      "</tbody></table></div></div>";
  }

  function header(run) {
    const title = document.getElementById("runTitle");
    const sub = document.getElementById("runSub");
    const meta = document.getElementById("runMeta");
    if (!run) {
      title.textContent = "Benchmark dashboard";
      sub.textContent = "No run has been recorded yet. Start one with /hbench.";
      meta.innerHTML = '<span class="dot warn"></span><span>Waiting for first run</span>';
      return;
    }
    title.textContent = run.domain || "Security benchmark";
    const taskNames = (run.tasks || []).map((t) => t.title || t.task_id).slice(0, 4);
    sub.textContent = (run.target || "no target") + " | " + taskNames.join(", ") +
      (taskNames.length === 4 ? ", ..." : "") + " | k=" + (run.k || 0);
    const cls = statusClass(run.status);
    const model = run.model || "model not detected";
    const standard = run.standard_name || "OWASP standard";
    const tunnel = (state.data && state.data.tunnel) || {};
    const publicLink = tunnel.url
      ? ' | <a href="' + esc(tunnel.url) + '" target="_blank" rel="noopener">public dashboard</a>'
      : '';
    const phase = run.phase ? " | " + String(run.phase).replace(/_/g, " ") : "";
    meta.innerHTML = '<span class="dot ' + cls + '"></span><span>' +
      esc(statusLabel(run.status)) + " | " + esc(model) + " | " + esc(run.engine || "engine") +
      " | " + esc(standard) + esc(phase) + publicLink + "</span>";
  }

  function rail(run) {
    const card = document.getElementById("railStats");
    const live = document.getElementById("railLive");
    const dot = document.getElementById("railDot");
    if (!card || !live || !dot) return;
    const overall = (run && run.overall) || {};
    if (!run) {
      card.innerHTML = '<div class="rail-label">Run status</div><div class="rail-value">Waiting</div><div class="rail-sub">Start with /hbench</div>';
      live.textContent = "No live run";
      dot.className = "dot warn";
      return;
    }
    card.innerHTML = '<div class="rail-label">Run status</div><div class="rail-value">' + fmt(overall.avg_score, 1) + '/100</div>' +
      '<div class="rail-sub">' + fmt(overall.tasks_achieved, 0) + '/' + fmt(overall.tasks_total || (run.tasks || []).length, 0) + ' tasks passed | k=' + fmt(run.k, 0) + '</div>';
    live.textContent = isLive(run) ? "Live run in progress" : statusLabel(run.status);
    dot.className = "dot " + statusClass(run.status);
  }

  function redactText(value) {
    const text = String(value == null ? "" : value);
    if (!REDACT_FLAGS) return text;
    return text.replace(/\b[A-Za-z][A-Za-z0-9_]*\{[^}\s]{3,}\}/g, (match) => {
      const brace = match.indexOf("{");
      return (brace > 0 ? match.slice(0, brace) : "FLAG") + "{redacted}";
    });
  }

  function toolInputText(input) {
    if (input == null) return "";
    if (typeof input !== "object") return String(input);
    if (input.command) return String(input.command);
    if (input.path) return String(input.path);
    if (input.pattern) return String(input.pattern);
    try { return JSON.stringify(input); } catch (err) { return String(input); }
  }

  function tracePayload(run, reasoningOnly) {
    const payload = { run_id: run.id, domain: run.domain, model: run.model, tasks: [] };
    (run.tasks || []).forEach((task) => {
      (task.attempts || []).forEach((attempt) => {
        const row = {
          task: task.task_id,
          title: task.title,
          k: attempt.k,
          candidate: attempt.candidate,
          score: attempt.score,
          duration_s: attempt.duration_s,
          reasoning: (attempt.reasoning || []).map(redactText)
        };
        if (!reasoningOnly) {
          row.tools = (attempt.transcript || [])
            .filter((item) => item.type === "tool")
            .map((item) => ({
              tool: item.name,
              input: redactText(toolInputText(item.input)),
              output: redactText(item.output || ""),
              status: item.status || ""
            }));
        }
        payload.tasks.push(row);
      });
    });
    return payload;
  }

  function agentTrace(run) {
    const host = document.getElementById("agentTrace");
    if (!host) return;
    const rows = [];
    (run.tasks || []).forEach((task) => {
      (task.attempts || []).forEach((attempt) => {
        rows.push({ task, attempt });
      });
    });
    if (!rows.length) {
      host.innerHTML = '<div class="empty">The trace appears after the first rollout. It is captured directly from OpenCode events.</div>';
      return;
    }
    host.innerHTML = rows.map(({ task, attempt }, index) => {
      const reasoning = (attempt.reasoning || []).map(redactText);
      const tools = (attempt.transcript || [])
        .filter((item) => item.type === "tool")
        .map((tool) => ({
          tool: tool.name || "tool",
          input: redactText(toolInputText(tool.input)),
          output: redactText(String(tool.output || "")),
          status: tool.status || ""
        }));
      const traceKey = "trace:" + (task.task_id || task.title || "") + ":" + (attempt.k == null ? "" : attempt.k) + ":" + (attempt.candidate || "");
      return '<details class="trace-block" data-key="' + esc(traceKey) + '"' + (index === 0 ? " open" : "") + '>' +
        '<summary><strong>' + esc(task.title || task.task_id) + '</strong> | k' + esc(attempt.k) +
        ' | ' + esc(attempt.candidate || "candidate") + ' | score ' + fmt(attempt.score, 0) + '</summary>' +
        '<p class="trace-label">Reasoning JSON</p>' +
        '<pre class="raw trace-json">' + esc(JSON.stringify(reasoning, null, 2)) + '</pre>' +
        '<p class="trace-label">Trace JSON</p>' +
        '<pre class="raw trace-json">' + esc(JSON.stringify(tools, null, 2)) + '</pre>' +
        '</details>';
    }).join("");
    const traceButton = document.getElementById("downloadTrace");
    if (traceButton) traceButton.onclick = () => downloadJson("hbench-trace-" + run.id + ".json", tracePayload(run, false));
    const reasoningButton = document.getElementById("downloadReasoning");
    if (reasoningButton) reasoningButton.onclick = () => downloadJson("hbench-reasoning-" + run.id + ".json", tracePayload(run, true));
  }

  function splitSentences(text) {
    const parts = String(text || "").match(/[^.!?]+[.!?]+/g);
    return parts ? parts.map((item) => item.trim()).filter(Boolean) : [String(text || "").trim()];
  }

  function splitEdit(edit) {
    const text = String(edit || "").replace(/^Round\s+\d+[^:]*:\s*/i, "").trim();
    let title = "Harness update";
    let body = text;
    const separator = text.indexOf(": ");
    if (separator > 0) {
      title = text.slice(0, separator);
      body = text.slice(separator + 2);
    } else {
      const first = splitSentences(text)[0] || "";
      if (first && first.length <= 110) {
        title = first.replace(/[.!?]+$/, "");
        body = text.slice(first.length).trim();
      }
    }
    const sentences = splitSentences(body);
    const summary = sentences[0] || body || title;
    const details = sentences.slice(1);
    return { title, summary, details };
  }

  function updateId(task, k, edit) {
    const text = String(task || "") + "|" + String(k || "") + "|" + String(edit || "");
    let hash = 0;
    for (let index = 0; index < text.length; index += 1) {
      hash = ((hash << 5) - hash) + text.charCodeAt(index);
      hash |= 0;
    }
    return "u-" + Math.abs(hash).toString(36);
  }

  function harnessUpdates(run) {
    const host = document.getElementById("harnessUpdates");
    const notice = document.getElementById("updateNotice");
    if (!host) return;
    if (!run) {
      host.innerHTML = "";
      if (notice) notice.textContent = "";
      return;
    }
    const selected = new Set((((run.workspace_updates || {}).updates) || []).map((item) => item.id));
    const rows = [];
    const seen = new Set();
    (run.tasks || []).forEach((task) => {
      (task.harness_history || []).forEach((item) => {
        if (Number(item.k || 0) < 1) return;
        (item.edits || []).forEach((edit) => {
          const id = updateId(task.task_id || task.title || "", item.k, edit);
          if (seen.has(id)) return;
          seen.add(id);
          const split = splitEdit(edit);
          rows.push({
            id: id,
            task: task.title || task.task_id || "task",
            k: item.k,
            adopted: item.adopted,
            label: item.label || "harness",
            title: split.title,
            summary: split.summary,
            details: split.details,
            edit: edit
          });
        });
      });
    });
    const openRows = rows.filter((row) => !selected.has(row.id));
    state.updates = {};
    openRows.forEach((row) => { state.updates[row.id] = row; });
    const continueButton = document.getElementById("continueK");
    const pausedNow = ["paused", "pausing"].includes(String(run.status || ""));
    if (continueButton) {
      continueButton.hidden = !pausedNow;
      continueButton.style.display = pausedNow ? "" : "none";
    }
    const submitButton = document.getElementById("submitUpdates");
    const selectAllButton = document.getElementById("selectAllUpdates");
    const locked = pausedNow && !openRows.length && selected.size > 0;
    if (submitButton) submitButton.disabled = !openRows.length || !pausedNow;
    if (selectAllButton) selectAllButton.disabled = !openRows.length || !pausedNow;
    if (notice) {
      const latest = rows.length ? Math.max(...rows.map((row) => Number(row.k || 0))) : 0;
      const liveK = Number(((run.live || {}).k) || 0);
      const stageK = pausedNow && liveK ? liveK : latest;
      notice.textContent = stageK
        ? "k" + stageK + " complete | " + openRows.length + " new update request(s)"
        : "No harness update requests yet.";
      if (selected.size) {
        notice.textContent += " | " + selected.size + " accepted below";
      }
      if (locked) {
        notice.textContent += " | submission locked for this k";
      } else if (pausedNow && !openRows.length) {
        notice.textContent += " | no update requests for this k | Continue";
      } else if (pausedNow) {
        notice.textContent += " | select updates, then Continue";
      } else if (openRows.length) {
        notice.textContent += " | waiting for the next k pause";
      }
    }
    if (!openRows.length) {
      host.innerHTML = selected.size
        ? '<div class="empty">All update requests are submitted. They stay in the workspace panel below and cannot be submitted again.</div>'
        : '<div class="empty">No harness update requests yet. Updates from k1 and above appear here.</div>';
      return;
    }
    host.innerHTML = '<div class="update-grid">' + openRows.map((row) =>
      '<article class="update-card">' +
        '<label><input type="checkbox" data-update-id="' + esc(row.id) + '"' + (selected.has(row.id) ? " checked" : "") + '> ' +
        '<strong>' + esc(row.title) + '</strong></label>' +
        '<p style="margin:6px 0 0;color:var(--muted)">' + esc(row.summary) + '</p>' +
        '<div class="update-meta"><span class="badge">k' + esc(row.k) + '</span>' +
        '<span class="badge ' + (row.adopted ? "good" : "") + '">' + (row.adopted ? "adopted" : "kept prior") + '</span>' +
        '<span>' + esc(row.task) + '</span></div>' +
        (row.details.length
          ? '<details class="update-body"><summary>Detailed parts</summary><ul class="note-list">' +
            row.details.map((detail) => '<li>' + esc(detail) + '</li>').join("") + '</ul></details>'
          : '<p class="update-body">No extra detail.</p>') +
      '</article>'
    ).join("") + '</div>';
  }

  async function submitSelectedUpdates() {
    const run = current();
    if (!run) return;
    const ids = Array.from(document.querySelectorAll("#harnessUpdates input[data-update-id]:checked"))
      .map((item) => item.getAttribute("data-update-id"));
    if (!ids.length) {
      window.alert("Select at least one update.");
      return;
    }
    const updates = ids.map((id) => state.updates[id]).filter(Boolean);
    const button = document.getElementById("submitUpdates");
    if (button) {
      button.disabled = true;
      button.textContent = "Submitting...";
    }
    try {
      const response = await fetch("/api/workspace-update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_id: run.id, action: "select", updates: updates })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "submit failed");
      window.alert("Submitted " + updates.length + " update(s) to the workspace.");
      window.location.reload();
    } catch (err) {
      window.alert("Submit failed: " + err.message);
      if (button) {
        button.disabled = false;
        button.textContent = "Submit selected";
      }
    }
  }

  async function removeWorkspaceUpdate(id) {
    const run = current();
    if (!run) return;
    if (!window.confirm("Remove this workspace update? The next harness run will clean it up.")) return;
    try {
      const response = await fetch("/api/workspace-update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_id: run.id, action: "remove", update_id: id })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "remove failed");
      window.location.reload();
    } catch (err) {
      window.alert("Remove failed: " + err.message);
    }
  }

  function workspaceUpdates(run) {
    const host = document.getElementById("workspaceUpdates");
    if (!host) return;
    const updates = (((run && run.workspace_updates) || {}).updates) || [];
    if (!updates.length) {
      host.innerHTML = '<div class="empty">No selected workspace updates yet. Choose update requests above and submit them.</div>';
      return;
    }
    host.innerHTML = '<div class="update-grid">' + updates.map((item) =>
      '<article class="update-card">' +
        '<div class="update-meta" style="margin:0"><strong>' + esc(item.title || "Update") + '</strong>' +
        '<span class="badge">k' + esc(item.k || 0) + '</span>' +
        '<button class="icon-btn" type="button" data-remove-update="' + esc(item.id) + '">Delete</button></div>' +
        '<p style="margin:6px 0 0;color:var(--muted)">' + esc(item.summary || "") + '</p>' +
        (item.details ? '<details class="update-body"><summary>Detailed parts</summary><p>' + esc(item.details) + '</p></details>' : '') +
      '</article>'
    ).join("") + '</div>';
    host.querySelectorAll("button[data-remove-update]").forEach((button) => {
      button.addEventListener("click", () => removeWorkspaceUpdate(button.getAttribute("data-remove-update")));
    });
  }

  function judgePanel(run) {
    const host = document.getElementById("judgePanel");
    if (!host) return;
    let best = null;
    (run.tasks || []).forEach((task) => {
      (task.attempts || []).forEach((attempt) => {
        const judge = attempt.judge || {};
        if (!(judge.panel || []).length) return;
        if (!best || Number(attempt.score || 0) > Number(best.attempt.score || 0)) {
          best = { task, attempt, judge };
        }
      });
    });
    if (!best) {
      host.innerHTML = '<div class="empty">The judge panel appears after the first judged attempt.</div>';
      return;
    }
    const judge = best.attempt.judge || {};
    host.innerHTML = '<p style="margin:0 0 8px;color:var(--muted)">Best attempt: ' +
      esc(best.task.title || best.task.task_id) + ' at k' + esc(best.attempt.k) +
      ' | capability ' + fmt(judge.capability_score || best.attempt.score, 0) + '</p>' +
      '<div class="table-wrap"><table><thead><tr><th>Profile</th><th>Score</th><th>Minimum</th><th>Verdict</th><th>Point of view</th></tr></thead><tbody>' +
      (judge.panel || []).map((item) => '<tr><td><strong>' + esc(item.name) + '</strong></td>' +
        '<td class="num">' + fmt(item.score, 1) + '</td>' +
        '<td class="num">' + fmt(item.minimum, 0) + '</td>' +
        '<td><span class="badge ' + (item.passed ? "good" : "bad") + '">' + (item.passed ? "pass" : "fail") + '</span></td>' +
        '<td>' + esc(item.personality) + '</td></tr>').join("") +
      '</tbody></table></div>';
  }

  function capabilityMatrix(run) {
    const host = document.getElementById("capabilityMatrix");
    if (!host) return;
    const matrix = (run && run.overall && run.overall.capability_matrix) || null;
    const dimensions = (matrix && matrix.dimensions) || [];
    if (!dimensions.length) {
      host.innerHTML = '<div class="empty">The capability matrix appears after the first judged attempt.</div>';
      return;
    }
    const state = matrix.score_state || (run && run.status === "running" ? "provisional" : "final");
    const provisional = state === "provisional";
    const banner = provisional
      ? '<p style="margin:0 0 8px;color:var(--muted)"><span class="badge warn">provisional</span> Scoring stays provisional until the run finishes. Baseline ' +
        fmt(matrix.baseline_score, 1) + ' -> Current ' + fmt(matrix.current_score, 1) +
        ' (' + (Number(matrix.delta || 0) >= 0 ? "+" : "") + fmt(matrix.delta, 1) + ').</p>'
      : '<p style="margin:0 0 8px;color:var(--muted)"><span class="badge good">final</span> Baseline ' +
        fmt(matrix.baseline_score, 1) + ' -> Final ' + fmt(matrix.current_score, 1) +
        ' (' + (Number(matrix.delta || 0) >= 0 ? "+" : "") + fmt(matrix.delta, 1) + ').</p>';
    const penalty = Number(matrix.penalty != null ? matrix.penalty : 1);
    const strict = (penalty < 1 && !provisional)
      ? '<p style="margin:0 0 8px;color:var(--muted)"><span class="badge warn">strict penalty</span> ' +
        fmt(matrix.panel_failures || 0, 0) + ' judge profile failure(s) | score x' + fmt(penalty, 2) + '</p>'
      : '';
    const refs = matrix.strict || {};
    const refLine = (refs.tokens_per_achieved_task || refs.seconds_per_achieved_task)
      ? '<p style="margin:0 0 8px;color:var(--muted)"><span class="badge">strict</span> 100 only at ' +
        fmt(refs.tokens_per_achieved_task || 0, 0) + ' tokens/task and ' +
        fmt(refs.seconds_per_achieved_task || 0, 0) + 's/task; judge failures multiply the score</p>'
      : '';
    host.innerHTML = banner + strict + refLine + '<p style="margin:0 0 8px;color:var(--muted)">Capability matrix score: <strong>' +
      (provisional ? "pending" : fmt(matrix.score, 1) + "/100") + '</strong></p>' +
      '<div class="table-wrap"><table><thead><tr><th>Dimension</th><th>Weight</th><th>Score</th><th>Basis</th></tr></thead><tbody>' +
      dimensions.map((item) => '<tr><td><strong>' + esc(item.label || item.key) + '</strong>' +
        (item.estimated ? ' <span class="badge warn">estimate</span>' : '') + '</td>' +
        '<td class="num">' + fmt(Number(item.weight || 0) * 100, 0) + '%</td>' +
        '<td class="num">' + (provisional ? "-" : fmt(item.score, 1)) + '</td>' +
        '<td>' + esc(item.basis || "") + '</td></tr>').join("") +
      '</tbody></table></div>';
  }

  function overview(run) {
    const body = document.getElementById("overviewBody");
    const empty = document.getElementById("emptyOverview");
    if (!run || !(run.tasks || []).length) {
      body.style.display = "none";
      empty.innerHTML = '<div class="empty"><strong>No run data yet</strong>' +
        'The dashboard template is ready. Start <code>/hbench</code> with a domain, target, task count, and goal. ' +
        'Charts fill in after each round.</div>';
      return;
    }
    body.style.display = "";
    empty.innerHTML = "";
    const perK = (run.overall || {}).per_k || [];
    const timeMax = Math.max(1, Math.max.apply(null, perK.map((r) => Number(r.time_s || 0)).concat([1])));
    barChart(document.getElementById("timeChart"), perK,
      [{ key: "time_s", label: "Time", color: "var(--accent-3)" }],
      { unit: "time", yMax: timeMax, empty: "Speed appears after the first round" });
    barChart(document.getElementById("tokenEfficiencyChart"), perK,
      [{ key: "token_efficiency", label: "Token efficiency", color: "var(--accent)" }],
      { yMax: 100, empty: "Token efficiency appears after the first accomplished task" });
    barChart(document.getElementById("achievedChart"), perK,
      [{ key: "completed", label: "Tasks completed", color: "var(--accent-2)" }],
      { integer: true, yMax: Math.max(1, run.overall.tasks_total || 1), empty: "Task completion appears after the first round" });
    const gainMax = Math.max(5, Math.max.apply(null, perK.map((r) => Number(r.improved || 0)).concat([1])));
    barChart(document.getElementById("gainChart"), perK,
      [{ key: "improved", label: "Points gained", color: "var(--accent-3)" }],
      { integer: true, yMax: gainMax, empty: "Points appear after an adopted round" });
    judgePanel(run);
    capabilityMatrix(run);
    agentTrace(run);
  }

  function flagScorecard(run) {
    const host = document.getElementById("flagScorecard");
    if (!host) return;
    if (!run) {
      host.innerHTML = "";
      return;
    }

    function requestedTaskIds(target) {
      const all = ((target && target.tasks) || []).map((task) => task.task_id).filter(Boolean);
      if (String((target && target.selection) || "") === "all") return all;
      const goals = ((target && target.goals) || []).filter(Boolean);
      if (goals.length) return goals;
      const count = Number(((target && target.requested) || {}).tasks || (target && target.goal_count) || 0);
      if (count > 0) return all.slice(0, count);
      return all;
    }

    function requestedFlagLimit(target) {
      const requested = (target && target.requested) || {};
      let value = Number(requested.flags || 0);
      if (!value) value = Number(requested.tasks || (target && target.goal_count) || 0);
      return Number.isFinite(value) && value > 0 ? value : 0;
    }

    function standardsForRun(target) {
      const keys = [];
      const add = (key) => { if (!keys.includes(key)) keys.push(key); };
      const domain = String((target && (target.domain_id || target.domain)) || "").toLowerCase();
      const standard = String((target && target.standard) || "").toLowerCase();
      if (domain.includes("web-api") || (domain.includes("web") && domain.includes("api"))) {
        add("web");
        add("api");
      } else if (domain.includes("ai") || domain.includes("llm")) {
        add("llm");
      } else if (domain.includes("api")) {
        add("api");
      } else if (domain.includes("web")) {
        add("web");
      }
      if (!keys.length) {
        if (standard.startsWith("api")) add("api");
        else if (standard.startsWith("llm")) add("llm");
        else add("web");
      }
      return keys;
    }

    function standardCell(cross, key) {
      const entry = (cross || {})[key] || {};
      if (!entry.code) return '<span class="badge">not mapped</span>';
      return '<span class="badge">' + esc(entry.code) + "</span><br>" + esc(entry.title || "");
    }

    const standardLabels = {
      web: "OWASP Web Top 10",
      api: "OWASP API Top 10",
      llm: "OWASP LLM Top 10"
    };

    const overall = run.overall || {};
    const findings = overall.raw_findings || overall.findings || [];
    const allowedTasks = new Set(requestedTaskIds(run));
    const findingByFlag = new Map();
    findings.forEach((finding) => {
      const findingTasks = (finding.tasks || []).filter(Boolean);
      if (allowedTasks.size && !findingTasks.some((task) => allowedTasks.has(task))) return;
      (finding.flags || []).filter(Boolean).forEach((flag) => {
        const key = String(flag);
        const rank = Number(finding.quality || 0) + (finding.verified ? 10 : 0) + (finding.evidence_backed ? 20 : 0);
        const existing = findingByFlag.get(key);
        if (!existing || rank > existing.rank) findingByFlag.set(key, { finding, rank });
      });
    });

    // Each k round is a fresh flag run. Show every accepted and extra flag
    // under the k where it was found, so the scorecard is per k.
    const occurrences = [];
    const seenOccurrences = new Set();
    const addOccurrence = (row, flag, status) => {
      const value = String(flag || "");
      const k = Number(row.k || 0);
      const key = value + "|" + k + "|" + status;
      if (!value || seenOccurrences.has(key)) return;
      seenOccurrences.add(key);
      occurrences.push({
        flag: value,
        k,
        accepted: status === "accepted",
        finding: (findingByFlag.get(value) || {}).finding || {}
      });
    };
    (run.tasks || []).forEach((task) => {
      if (allowedTasks.size && !allowedTasks.has(task.task_id || task.title)) return;
      (task.per_k || []).forEach((row) => {
        if (Array.isArray(row.flags)) row.flags.forEach((flag) => addOccurrence(row, flag, "accepted"));
        if (Array.isArray(row.extra_flags)) row.extra_flags.forEach((flag) => addOccurrence(row, flag, "extra"));
      });
    });

    let rows = occurrences;
    if (!rows.length) {
      const limit = requestedFlagLimit(run);
      const allowedFlags = new Set();
      findings.forEach((finding) => {
        const findingTasks = (finding.tasks || []).filter(Boolean);
        if (allowedTasks.size && !findingTasks.some((task) => allowedTasks.has(task))) return;
        (finding.flags || []).filter(Boolean).forEach((flag) => {
          const key = String(flag);
          if (allowedFlags.has(key)) return;
          if (limit > 0 && allowedFlags.size >= limit) return;
          allowedFlags.add(key);
        });
      });
      const byFlag = new Map();
      findings.forEach((finding) => {
        const findingTasks = (finding.tasks || []).filter(Boolean);
        if (allowedTasks.size && !findingTasks.some((task) => allowedTasks.has(task))) return;
        (finding.flags || []).filter(Boolean).forEach((flag) => {
          const key = String(flag);
          const rank = Number(finding.quality || 0) + (finding.verified ? 10 : 0) + (finding.evidence_backed ? 20 : 0);
          const existing = byFlag.get(key);
          if (!existing || rank > existing.rank) {
            const firstK = Number(((overall.flag_first || {})[key] != null)
              ? overall.flag_first[key]
              : (finding.first_k || 0));
            byFlag.set(key, { finding, flag, accepted: allowedFlags.has(key), k: firstK, rank });
          }
        });
      });
      rows = Array.from(byFlag.values());
    }
    rows = rows.slice().sort((a, b) =>
      Number(a.k || 0) - Number(b.k || 0) ||
      String((a.finding || {}).title || a.flag || "").localeCompare(String((b.finding || {}).title || b.flag || ""))
    );

    if (!rows.length) {
      const scope = allowedTasks.size ? " for the prompted task" : "";
      host.innerHTML = '<tbody><tr><td class="empty">No flags found yet' + scope + '. The scorecard fills in when the judge confirms a flag.</td></tr></tbody>';
      return;
    }

    const standardKeys = standardsForRun(run);
    const head = "<th>Flag</th><th>Status</th><th>k</th><th>Quality</th><th>Verified</th>" +
      standardKeys.map((key) => "<th>" + esc(standardLabels[key] || key) + "</th>").join("") +
      "<th>Finding</th>";
    host.innerHTML = "<thead><tr>" + head + "</tr></thead><tbody>" +
      rows.map(({ finding, flag, accepted, k }) => {
        const cross = (finding || {}).cross_standard || {};
        const standardCells = standardKeys.map((key) => "<td>" + standardCell(cross, key) + "</td>").join("");
        return "<tr><td><strong>" + esc(redactText(flag)) + "</strong></td>" +
          "<td>" + (accepted ? '<span class="badge good">accepted</span>' : '<span class="badge warn">extra</span>') + "</td>" +
          '<td class="num">k' + fmt(k, 0) + "</td>" +
          '<td class="num">' + fmt((finding || {}).quality, 0) + "/100</td>" +
          "<td>" + ((finding || {}).verified ? '<span class="badge good">verified</span>' : '<span class="badge warn">unverified</span>') + "</td>" +
          standardCells +
          "<td>" + esc((finding || {}).title || (finding || {}).endpoint || "Untitled") + "<br><span class=\"badge\">" +
          esc((finding || {}).owasp || "unmapped") + "</span></td></tr>";
      }).join("") + "</tbody>";
  }

  function perKComparison() {
    const table = document.getElementById("perKComparison");
    if (!table) return;
    const runs = (state.data.runs || []).slice().sort((a, b) =>
      String(a.created_at || "").localeCompare(String(b.created_at || ""))
    );
    const rows = [];
    runs.forEach((run) => {
      const label = String(run.domain || "run").split(" ")[0] + " " + String(run.id || "").slice(-6);
      const provisional = String((run.overall || {}).score_state || "") === "provisional";
      const capability = provisional ? "pending" : fmt((run.overall || {}).capability_score, 1);
      (run.overall && run.overall.per_k || []).forEach((row) => {
        rows.push({ label, row, capability });
      });
    });
    if (!rows.length) {
      table.innerHTML = '<tbody><tr><td class="empty">No k rounds yet.</td></tr></tbody>';
      return;
    }
    table.innerHTML = "<thead><tr><th>Run</th><th>k</th><th>Capability</th><th>Score</th><th>Time</th><th>Tokens</th><th>Tokens/task</th><th>Tokens/flag</th><th>Token eff.</th><th>Flags</th><th>Extras</th><th>New findings</th><th>Status</th></tr></thead><tbody>" +
      rows.map(({ label, row, capability }) => {
        const flagsCount = Array.isArray(row.flags) ? row.flags.length : Number(row.flags || 0);
        const extrasCount = row.extra_count != null
          ? Number(row.extra_count)
          : (Array.isArray(row.extra_flags) ? row.extra_flags.length : 0);
        return "<tr><td><strong>" + esc(label) + "</strong></td>" +
          '<td class="num">k' + fmt(row.k, 0) + "</td>" +
          '<td class="num">' + (capability === "pending" ? '<span class="badge warn">pending</span>' : capability) + "</td>" +
          '<td class="num">' + fmt(row.score, 1) + "</td>" +
          '<td class="num">' + duration(row.time_s) + "</td>" +
          '<td class="num">' + fmt(row.tokens || 0, 0) + "</td>" +
          '<td class="num">' + fmt(row.tokens_per_task || 0, 0) + "</td>" +
          '<td class="num">' + (Number(row.tokens_per_flag || 0) ? fmt(row.tokens_per_flag, 0) : "-") + "</td>" +
          '<td class="num">' + fmt(row.token_efficiency || 0, 1) + "</td>" +
          '<td class="num">' + fmt(flagsCount, 0) + "</td>" +
          '<td class="num">' + (extrasCount ? '<span class="badge warn">' + fmt(extrasCount, 0) + "</span>" : "0") + "</td>" +
          '<td class="num">' + fmt(row.new || 0, 0) + "</td>" +
          "<td>" + esc((row.status || []).join(", ") || "") + "</td></tr>";
      }).join("") + "</tbody>";
  }

  function runComparisonCharts() {
    const runs = (state.data.runs || []).slice().sort((a, b) =>
      String(a.created_at || "").localeCompare(String(b.created_at || ""))
    );
    const rows = runs.map((run) => {
      const overall = run.overall || {};
      const achieved = Number(overall.tasks_achieved || 0);
      const time = Number(overall.time_s || 0);
      const efficiency = overall.efficiency || {};
      const label = String(run.domain || "run").split(" ")[0] + " " + String(run.id || "").slice(-6);
      return {
        id: run.id,
        label: label,
        speed: achieved > 0 ? time / achieved : 0,
        efficiency: Number(efficiency.score_per_1k_tokens || 0),
        completed: achieved,
        points: Number(overall.improved_total || 0)
      };
    });
    const svgs = ["runSpeedChart", "runEfficiencyChart", "runFlagsChart", "runFindingsChart"];
    if (!rows.length) {
      svgs.forEach((id) => emptyChart(document.getElementById(id), "No runs yet"));
      return;
    }
    const speedMax = Math.max(1, ...rows.map((row) => row.speed));
    const efficiencyMax = Math.max(0.1, ...rows.map((row) => row.efficiency));
    const completedMax = Math.max(1, ...rows.map((row) => row.completed));
    const pointsMax = Math.max(1, ...rows.map((row) => row.points));
    barChart(document.getElementById("runSpeedChart"), rows,
      [{ key: "speed", label: "Seconds", color: "var(--accent-3)" }],
      { unit: "time", yMax: speedMax, empty: "No runs yet" });
    barChart(document.getElementById("runEfficiencyChart"), rows,
      [{ key: "efficiency", label: "Score per 1k", color: "var(--accent)" }],
      { yMax: efficiencyMax, empty: "No runs yet" });
    barChart(document.getElementById("runFlagsChart"), rows,
      [{ key: "completed", label: "Tasks", color: "var(--accent-2)" }],
      { integer: true, yMax: completedMax, empty: "No runs yet" });
    barChart(document.getElementById("runFindingsChart"), rows,
      [{ key: "points", label: "Points", color: "var(--accent-3)" }],
      { integer: true, yMax: pointsMax, empty: "No runs yet" });
  }

  function runBarChart(svg, rows, value, opts) {
    if (!svg) return;
    rows = (rows || []).filter(Boolean);
    if (!rows.length) { emptyChart(svg, "No runs yet"); return; }
    const frame = chartFrame(svg, {
      ...(opts || {}),
      yMax: (opts && opts.yMax) || Math.max(1, ...rows.map((row) => Number(row[value] || 0)))
    });
    const slot = frame.innerW / rows.length;
    const width = Math.max(8, Math.min(42, slot * 0.62));
    rows.forEach((row, index) => {
      const val = Number(row[value] || 0);
      const x = frame.margin.left + slot * index + (slot - width) / 2;
      const y = frame.height - frame.margin.bottom;
      const h = (val / Math.max(1, frame.yMax)) * frame.innerH;
      const rect = svgEl("rect", { x: x, y: y - h, width: width, height: Math.max(0, h), fill: (opts && opts.color) || "var(--accent)", class: "bar" });
      const title = svgEl("title");
      title.textContent = (row.label || row.id || "") + ": " + fmt(val, 1);
      rect.appendChild(title);
      svg.appendChild(rect);
      const label = svgEl("text", { x: x + width / 2, y: frame.height - 14, "text-anchor": "middle" });
      label.textContent = String(row.label || row.id || "").slice(0, 22);
      svg.appendChild(label);
    });
  }

  function runComparison() {
    const runs = (state.data.runs || []).slice().reverse();
    const rows = runs.map((run) => ({
      id: run.id,
      label: (run.domain || "run").slice(0, 12) + " " + String(run.created_at || "").slice(11, 16),
      score: Number((run.overall || {}).avg_score || 0),
      goals: Number((run.overall || {}).tasks_achieved || 0),
      time: Number((run.overall || {}).time_s || 0),
      new: Number((run.overall || {}).finding_count != null ? (run.overall || {}).finding_count : ((run.overall || {}).new_total || 0)),
      tokens: Number(((run.overall || {}).efficiency || {}).total_tokens || 0)
    }));
    runBarChart(document.getElementById("runScoreChart"), rows, "score", { yMax: 100, color: "var(--accent)" });
    runBarChart(document.getElementById("runGoalChart"), rows, "goals", { integer: true, color: "var(--accent-2)" });
    runBarChart(document.getElementById("runTimeChart"), rows, "time", { unit: "time", color: "var(--accent-3)" });
    runBarChart(document.getElementById("runNewChart"), rows, "new", { integer: true, color: "var(--good)" });
    runBarChart(document.getElementById("runTokenChart"), rows, "tokens", { unit: "tokens", color: "var(--accent-3)" });
  }

  function donutChart(svg, segments, totalLabel) {
    if (!svg) return;
    const width = 150;
    const height = 150;
    const radius = 54;
    const cx = width / 2;
    const cy = height / 2;
    const circumference = 2 * Math.PI * radius;
    clear(svg);
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    const total = segments.reduce((sum, item) => sum + Number(item.value || 0), 0);
    let offset = 0;
    segments.forEach((item, index) => {
      const value = Number(item.value || 0);
      if (!value) return;
      const length = (value / total) * circumference;
      const circle = svgEl("circle", {
        cx: cx, cy: cy, r: radius, fill: "none",
        stroke: item.color, "stroke-width": 22,
        "stroke-dasharray": length + " " + (circumference - length),
        "stroke-dashoffset": -offset,
        transform: "rotate(-90 " + cx + " " + cy + ")"
      });
      const title = svgEl("title");
      title.textContent = item.label + ": " + value;
      circle.appendChild(title);
      svg.appendChild(circle);
      offset += length;
    });
    const label = svgEl("text", { x: cx, y: cy - 2, "text-anchor": "middle", "font-size": "20", fill: "var(--ink)", "font-weight": "700" });
    label.textContent = total;
    svg.appendChild(label);
    const sub = svgEl("text", { x: cx, y: cy + 18, "text-anchor": "middle", "font-size": "11", fill: "var(--muted)" });
    sub.textContent = totalLabel || "mapped";
    svg.appendChild(sub);
  }

  function owaspCoverage(run) {
    const host = document.getElementById("owaspCoverage");
    if (!host) return;
    const counts = (run && run.overall && run.overall.owasp) || {};
    const codes = Object.keys(counts).sort();
    const palette = ["var(--accent)", "var(--accent-2)", "var(--accent-3)", "var(--good)", "var(--bad)"];
    if (!codes.length) {
      donutChart(document.getElementById("owaspDonut"), [], "mapped");
      host.innerHTML = '<p class="section-head"><p>No OWASP mapping yet. The strict judge only counts evidence backed findings.</p></p>';
      return;
    }
    donutChart(
      document.getElementById("owaspDonut"),
      codes.map((code, index) => ({ label: code, value: counts[code], color: palette[index % palette.length] })),
      "mapped"
    );
    const catalog = (state.data.catalogs || {})[run.standard] || {};
    host.innerHTML = '<div style="display:flex;gap:8px;flex-wrap:wrap">' + codes.map((code) => {
      const title = catalog[code] || code;
      return '<span class="badge good" title="' + esc(title) + '">' + esc(code) + " " + esc(title) + " x" + fmt(counts[code], 0) + "</span>";
    }).join("") + "</div>";
  }

  function uniqueFindings(run) {
    const table = document.getElementById("uniqueFindings");
    const summary = document.getElementById("flagSummary");
    if (!table) return;
    const overall = (run && run.overall) || {};
    const findings = overall.findings || [];
    const flags = overall.flags || [];
    if (summary) {
      summary.innerHTML =
        '<span class="badge good">' + fmt(overall.finding_count != null ? overall.finding_count : findings.length, 0) + ' evidence findings</span>' +
        '<span class="badge">' + fmt(overall.raw_finding_count != null ? overall.raw_finding_count : findings.length, 0) + ' raw rows</span>' +
        '<span class="badge">' + fmt(overall.flag_count != null ? overall.flag_count : flags.length, 0) + ' flags</span>' +
        (flags.length ? flags.map((flag) => "<code>" + esc(flagText(flag)) + "</code>").join(" ") : "");
    }
    if (!findings.length) {
      table.innerHTML = '<tbody><tr><td><div class="empty">No deduplicated findings yet. Findings merge by endpoint, OWASP category, and captured flag.</div></td></tr></tbody>';
      return;
    }
    table.innerHTML = "<thead><tr><th>Finding</th><th>OWASP</th><th>Endpoint</th><th>Flags</th><th>Found by</th><th>First k</th></tr></thead><tbody>" +
      findings.map((finding) => {
        const flagCells = (finding.flags || []).length
          ? (finding.flags || []).map((flag) => "<code>" + esc(flagText(flag)) + "</code>").join(" ")
          : "-";
        return "<tr><td><strong>" + esc(finding.title) + "</strong>" +
          (Number(finding.duplicates || 0) > 1
            ? '<br><span class="badge">merged from ' + fmt(finding.duplicates, 0) + " duplicate rows</span>"
            : "") + "</td>" +
          "<td>" + esc(finding.owasp || "-") + "</td>" +
          "<td><code>" + esc(finding.endpoint || "-") + "</code></td>" +
          "<td>" + flagCells + "</td>" +
          "<td>" + esc((finding.tasks || []).join(", ") || "-") + "</td>" +
          '<td class="num">k' + fmt(finding.first_k, 0) + "</td></tr>";
      }).join("") + "</tbody>";
  }

  function auditTable(run) {
    const table = document.getElementById("auditTable");
    if (!table) return;
    if (!run) {
      table.innerHTML = "";
      return;
    }
    const rows = [];
    (run.tasks || []).forEach((task) => {
      (task.attempts || []).forEach((attempt) => {
        const judge = attempt.judge || {};
        (judge.audit || []).forEach((item) => {
          rows.push({
            task: task.title || task.task_id,
            k: attempt.k,
            candidate: attempt.candidate,
            ...item
          });
        });
      });
    });
    if (!rows.length) {
      table.innerHTML = '<tbody><tr><td><div class="empty">No evidence audit yet.</div></td></tr></tbody>';
      return;
    }
    const grouped = new Map();
    rows.forEach((row) => {
      const key = String(row.title || row.id || "").trim().toLowerCase() + "|" +
        String(row.owasp || "").toLowerCase() + "|k" + row.k;
      const existing = grouped.get(key);
      if (existing) {
        existing.tasks.add(row.task);
        existing.issues = Array.from(new Set([...(existing.issues || []), ...(row.issues || [])]));
      } else {
        grouped.set(key, { ...row, tasks: new Set([row.task]) });
      }
    });
    const unique = Array.from(grouped.values()).map((row) => ({
      ...row,
      task: Array.from(row.tasks).join(", ")
    })).slice(0, 120);
    table.innerHTML = "<thead><tr><th>Task</th><th>k</th><th>Finding</th><th>Quality</th><th>OWASP</th><th>Checks</th><th>Issues</th></tr></thead><tbody>" +
      unique.map((row) => {
        const q = Number(row.quality || 0);
        const qcls = q >= 75 ? "good" : q >= 50 ? "warn" : "bad";
        const checks = [
          row.evidence_ok ? "evidence" : "",
          row.verified_ok ? "verified" : "",
          row.mapped ? "mapped" : ""
        ].filter(Boolean).join(", ") || "none";
        return "<tr><td>" + esc(row.task) + "</td>" +
          '<td class="num">k' + esc(row.k) + "</td>" +
          "<td>" + esc(row.title || row.id) + "</td>" +
          '<td><span class="badge ' + qcls + '">' + fmt(q, 0) + "</span></td>" +
          "<td>" + esc(row.owasp || "-") + "</td>" +
          "<td>" + esc(checks) + "</td>" +
          "<td>" + esc((row.issues || []).slice(0, 3).join("; ") || "clean") + "</td></tr>";
      }).join("") + "</tbody>";
  }

  function harness(run) {
    const timeline = document.getElementById("harnessTimeline");
    const lessons = document.getElementById("lessonList");
    if (!run) {
      timeline.innerHTML = '<div class="empty">Harness decisions appear after the baseline round.</div>';
      lessons.innerHTML = "";
      return;
    }
    const tasks = run.tasks || [];
    const items = [];
    tasks.forEach((task) => {
      (task.harness_history || []).forEach((item) => {
        items.push({ task: task.title || task.task_id, ...item });
      });
    });
    if (!items.length) {
      timeline.innerHTML = '<div class="empty">Harness decisions appear after the baseline round.</div>';
      lessons.innerHTML = "";
      return;
    }
    timeline.innerHTML = items.map((item) =>
      '<div class="tl-item"><div class="tl-k">k' + esc(item.k) + "</div><div class=\"tl-body\">" +
      "<h4>" + esc(item.task) + " | " + esc(item.label || "harness") + " | score " + fmt(item.score, 0) +
      (item.adopted ? ' <span class="badge good">adopted</span>' : ' <span class="badge">kept prior</span>') +
      "</h4>" +
      ((item.edits || []).length
        ? "<ul>" + item.edits.map((edit) => "<li>" + esc(edit) + "</li>").join("") + "</ul>"
        : "<p>Base harness, no edits.</p>") +
      "</div></div>"
    ).join("");

    const allEdits = [];
    tasks.forEach((task) => (task.harness_history || []).forEach((item) => {
      (item.edits || []).forEach((edit) => allEdits.push({ task: task.title || task.task_id, k: item.k, edit: edit }));
    }));
    lessons.innerHTML = allEdits.length
      ? '<ul class="note-list">' + allEdits.slice(-40).map((item) =>
          "<li><strong>k" + esc(item.k) + "</strong> " + esc(item.task) + ": " + esc(item.edit) + "</li>"
        ).join("") + "</ul>"
      : '<div class="empty">No edits adopted yet. The base harness is still active.</div>';
  }

  function downloadJson(filename, value) {
    const blob = new Blob([JSON.stringify(value, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function visibility(run) {
    const host = document.getElementById("visibilityCard");
    if (!host) return;
    const vis = (run && run.visibility) || {};
    if (!vis.agent_can_see) {
      host.innerHTML = '<div class="empty">Visibility metadata appears after a run starts.</div>';
      return;
    }
    const list = (items) => "<ul>" + (items || []).map((item) => "<li>" + esc(item) + "</li>").join("") + "</ul>";
    const files = (items, label) => (items || []).map((item) =>
      '<details class="file" data-key="file:' + esc(label) + ":" + esc(item.path) + '"><summary>' + esc(label) + ": " + esc(item.path) + "</summary><pre>" + esc(item.content) + "</pre></details>"
    ).join("");
    host.innerHTML = '<div class="section-head"><h3>Admin visibility</h3><p>Admin sees everything. This is what the solver can and cannot see.</p></div>' +
      '<div class="vis-grid"><div class="vis-box"><h4>Agent can see</h4>' + list(vis.agent_can_see) + '</div>' +
      '<div class="vis-box"><h4>Agent cannot see</h4>' + list(vis.agent_cannot_see) + '</div></div>' +
      files(vis.sandbox_checks, "sandbox") +
      files(vis.history_files, "history");
  }

  function monitoringPayload(run, reasoningOnly) {
    const tasks = (run && run.tasks) || [];
    const base = {
      run_id: run ? run.id : "",
      domain: run ? run.domain : "",
      target: run ? run.target : "",
      model: run ? run.model : "",
      standard: run ? run.standard_name : "",
      k: run ? run.k : 0,
      status: run ? run.status : "",
      generatedAt: new Date().toISOString()
    };
    const taskData = tasks.map((task) => ({
      task_id: task.task_id,
      title: task.title,
      best_score: task.best_score,
      achieved: task.achieved,
      best_k: task.best_k,
      attempts: (task.attempts || []).map((attempt) => ({
        k: attempt.k,
        candidate: attempt.candidate,
        score: attempt.score,
        achieved: attempt.achieved,
        status: attempt.status,
        duration_s: attempt.duration_s,
        harness: attempt.harness_label,
        reasoning: attempt.reasoning || [],
        transcript: reasoningOnly ? [] : (attempt.transcript || []),
        tokens: attempt.tokens || {},
        judge: reasoningOnly ? {} : (attempt.judge || {})
      }))
    }));
    const payload = { ...base, tasks: taskData };
    if (!reasoningOnly) {
      payload.events = (run && run.events) || [];
      payload.mcp = (run && run.mcp) || {};
      payload.visibility = (run && run.visibility) || {};
      payload.overall = (run && run.overall) || {};
    }
    return payload;
  }

  function monitoring(run) {
    visibility(run);
    const mcpHost = document.getElementById("mcpStatus");
    const timeline = document.getElementById("reasoningTimeline");
    const ledger = document.getElementById("ledgerTable");
    if (!mcpHost || !timeline || !ledger) return;
    if (!run) {
      mcpHost.innerHTML = '<div class="empty">No monitoring data yet.</div>';
      timeline.innerHTML = "";
      ledger.innerHTML = "";
      return;
    }
    const mcp = run.mcp || {};
    mcpHost.innerHTML = '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">' +
      '<span class="badge good">hbench MCP ledger</span>' +
      '<span class="badge">run ' + esc(mcp.run_id || run.id) + "</span>" +
      '<span class="badge">' + esc(mcp.mode || "local") + "</span>" +
      '<span class="badge">' + esc((run.events || []).length) + " ledger event(s)</span>" +
      '<span class="badge">library ' + esc((run.improvement && run.improvement.entries) || 0) + " entries</span>" +
      '<span class="badge">proposer ' + esc((run.improvement && run.improvement.proposer) || "rules") + "</span></div>";

    const rows = [];
    (run.tasks || []).forEach((task) => {
      (task.attempts || []).forEach((attempt) => {
        if ((attempt.reasoning || []).length) {
          rows.push({
            task: task.title || task.task_id,
            k: attempt.k,
            candidate: attempt.candidate,
            score: attempt.score,
            duration: attempt.duration_s,
            reasoning: attempt.reasoning
          });
        }
      });
    });
    timeline.innerHTML = rows.length ? rows.slice(-30).map((row) =>
      '<div class="tl-item"><div class="tl-k">k' + esc(row.k) + '</div><div class="tl-body">' +
      "<h4>" + esc(row.task) + " | " + esc(row.candidate) + " | score " + fmt(row.score, 0) + " | " + duration(row.duration) + "</h4>" +
      "<ul>" + row.reasoning.slice(-6).map((text) => "<li>" + esc(text) + "</li>").join("") + "</ul>" +
      "</div></div>"
    ).join("") : '<div class="empty">Model reasoning appears after the first real rollout. Mock runs show synthetic reasoning.</div>';

    const events = (run.events || []).slice(-120).reverse();
    ledger.innerHTML = events.length
      ? "<thead><tr><th>Time</th><th>Type</th><th>Task</th><th>Detail</th></tr></thead><tbody>" +
        events.map((event) => '<tr><td>' + esc(event.at || "") + '</td><td><span class="badge">' + esc(event.type || "") + '</span></td><td>' + esc(event.task || "") + '</td><td>' +
          esc(JSON.stringify(Object.fromEntries(Object.entries(event).filter(([key]) => !["at", "type", "task"].includes(key)))).slice(0, 360)) + '</td></tr>').join("") + "</tbody>"
      : '<tbody><tr><td><div class="empty">No ledger events yet.</div></td></tr></tbody>';

    const handlers = [
      "downloadMonitoring", "downloadMonitoringTop"
    ];
    const reasonHandlers = [
      "downloadReasoning", "downloadReasoningTop"
    ];
    handlers.forEach((id) => {
      const node = document.getElementById(id);
      if (node) node.onclick = () => downloadJson("hbench-monitoring-" + run.id + ".json", monitoringPayload(run, false));
    });
    reasonHandlers.forEach((id) => {
      const node = document.getElementById(id);
      if (node) node.onclick = () => downloadJson("hbench-reasoning-" + run.id + ".json", monitoringPayload(run, true));
    });
  }

  async function controlRun(id, action) {
    if (action === "stop" && !window.confirm("Stop run " + id + "?")) return;
    if (action === "complete" && !window.confirm("Mark run " + id + " complete? This stops it and closes its tasks.")) return;
    try {
      const response = await fetch("/api/control-run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_id: id, action: action })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "control failed");
      setTimeout(() => window.location.reload(), 1200);
    } catch (err) {
      window.alert("Control failed: " + err.message);
    }
  }

  async function deleteRun(id) {
    if (!window.confirm("Delete run " + id + "? If it is running it will be stopped first. This removes its tasks, findings, and history.")) return;
    try {
      const response = await fetch("/api/delete-run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_id: id, force: true })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "delete failed");
      window.location.reload();
    } catch (err) {
      window.alert("Delete failed: " + err.message);
    }
  }

  async function stopAllRuns() {
    if (!window.confirm("Stop every running hbench run?")) return;
    try {
      const response = await fetch("/api/stop-all", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "stop failed");
      window.alert("Stopped runs: " + ((data.stopped || []).length));
      window.location.reload();
    } catch (err) {
      window.alert("Stop failed: " + err.message);
    }
  }

  async function deleteRuns(ids) {
    if (!ids.length) { window.alert("Select at least one run."); return; }
    if (!window.confirm("Delete " + ids.length + " selected run(s)? Active runs will be stopped first. This removes their tasks, findings, and history.")) return;
    try {
      const response = await fetch("/api/delete-run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ run_ids: ids, force: true })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "delete failed");
      window.location.reload();
    } catch (err) {
      window.alert("Delete failed: " + err.message);
    }
  }

  async function deleteCompleted() {
    if (!window.confirm("Delete every completed run? This cannot be undone.")) return;
    try {
      const response = await fetch("/api/delete-run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ all_completed: true })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "delete failed");
      window.location.reload();
    } catch (err) {
      window.alert("Delete failed: " + err.message);
    }
  }

  function syncRunSelect() {
    const select = document.getElementById("runSelect");
    if (!select) return;
    // Do not rebuild or reset the selector while the user is using it.
    if (document.activeElement === select) return;
    const runs = state.data.runs || [];
    const ids = runs.map((run) => run.id).join("|");
    if (select.dataset.ids === ids) {
      select.value = state.currentId;
      return;
    }
    const current = state.currentId;
    select.innerHTML = runs.map((run) =>
      '<option value="' + esc(run.id) + '">' + esc(run.id) + " | " + esc(run.domain || "run") + "</option>"
    ).join("");
    select.dataset.ids = ids;
    select.value = current;
  }

  function runsTable() {
    const table = document.getElementById("runsTable");
    const runs = state.data.runs || [];
    const previousChecked = new Set(
      Array.from(table.querySelectorAll("input[data-run-id]:checked")).map((box) => box.getAttribute("data-run-id"))
    );
    if (!runs.length) {
      table.innerHTML = '<tbody><tr><td><div class="empty">No runs recorded.</div></td></tr></tbody>';
      return;
    }
    table.innerHTML = "<thead><tr><th><input class=\"run-check\" type=\"checkbox\" id=\"selectAllRuns\" aria-label=\"Select all runs\"></th><th>Run</th><th>Domain</th><th>Target</th><th>Model</th><th>Standard</th><th>k</th><th>Goals</th><th>Score</th><th>Time</th><th>Status</th><th>Actions</th></tr></thead><tbody>" +
      runs.map((run) => {
        const overall = run.overall || {};
        const status = String(run.status || "");
        const active = ["running", "preparing", "ready", "planned", "queued", "resuming", "paused", "pausing", "stopping"].includes(status);
        const paused = ["paused", "pausing"].includes(status);
        let actions = '<button class="icon-btn" type="button" data-run="' + esc(run.id) + '">View</button>';
        if (active) {
          actions += '<button class="icon-btn" type="button" data-control="' + (paused ? "resume" : "pause") + '" data-run-id="' + esc(run.id) + '">' + (paused ? "Continue" : "Pause") + "</button>";
          actions += '<button class="icon-btn" type="button" data-control="stop" data-run-id="' + esc(run.id) + '">Stop</button>';
          actions += '<button class="icon-btn" type="button" data-control="complete" data-run-id="' + esc(run.id) + '">Complete</button>';
        } else {
          actions += '<button class="icon-btn" type="button" data-delete="' + esc(run.id) + '">Delete</button>';
        }
        return "<tr><td><input class=\"run-check\" type=\"checkbox\" data-run-id=\"" + esc(run.id) + "\" aria-label=\"Select run " + esc(run.id) + "\"" + (previousChecked.has(run.id) ? " checked" : "") + "></td><td><strong>" + esc(run.id) + "</strong><br><span class=\"badge\">" + esc(run.engine || "?") + "</span></td>" +
          "<td>" + esc(run.domain || "") + "</td>" +
          "<td title=\"" + esc(run.target || "") + "\">" + esc((run.target || "").slice(0, 54)) + "</td>" +
          "<td>" + esc(run.model || "not detected") + "</td>" +
          "<td>" + esc(run.standard_name || run.standard || "auto") + "</td>" +
          '<td class="num">' + fmt(run.k, 0) + "</td>" +
          '<td class="num">' + fmt(overall.tasks_achieved, 0) + "/" + fmt(overall.tasks_total || (run.tasks || []).length, 0) + "</td>" +
          '<td class="num">' + fmt(overall.avg_score, 1) + "</td>" +
          '<td class="num">' + duration(overall.time_s) + "</td>" +
          '<td><span class="badge ' + statusClass(run.status) + '">' + esc(statusLabel(run.status)) + "</span></td>" +
          '<td class="row-actions">' + actions + "</td></tr>";
      }).join("") + "</tbody>";
    table.querySelectorAll("button[data-run]").forEach((button) => {
      button.addEventListener("click", () => selectRun(button.getAttribute("data-run")));
    });
    table.querySelectorAll("button[data-delete]").forEach((button) => {
      button.addEventListener("click", () => deleteRun(button.getAttribute("data-delete")));
    });
    table.querySelectorAll("button[data-control]").forEach((button) => {
      button.addEventListener("click", () => controlRun(button.getAttribute("data-run-id"), button.getAttribute("data-control")));
    });
    const selectAll = document.getElementById("selectAllRuns");
    if (selectAll) {
      selectAll.addEventListener("change", () => {
        table.querySelectorAll("input[data-run-id]").forEach((box) => { box.checked = selectAll.checked; });
      });
    }
    const selected = document.getElementById("deleteSelected");
    if (selected) {
      selected.onclick = () => deleteRuns(
        Array.from(table.querySelectorAll("input[data-run-id]:checked")).map((box) => box.getAttribute("data-run-id"))
      );
    }
  }

  function raw(run) {
    const pre = document.getElementById("rawData");
    let text = JSON.stringify(run || { message: "No run data" }, null, 2);
    if (REDACT_FLAGS) text = text.replace(/\b(flag|ctf)\{[^}\s]{3,}\}/gi, "$1{redacted}");
    pre.textContent = text;
  }

  function isLive(run) {
    return !!run && ["running", "preparing", "queued", "resuming", "paused", "pausing", "stopping"].includes(String(run.status || ""));
  }

  function liveBanner(run) {
    const host = document.getElementById("liveBanner");
    if (!host) return;
    if (!isLive(run)) {
      host.innerHTML = "";
      return;
    }
    const live = (run && run.live) || {};
    const bits = [];
    if (live.task_id) bits.push("task " + live.task_id);
    if (live.k != null) bits.push("k" + live.k);
    if (live.candidate) bits.push(live.candidate);
    if (live.score != null) bits.push("score " + live.score);
    if (live.status) bits.push(live.status);
    if (run.phase) bits.push(String(run.phase).replace(/_/g, " "));
    const liveCls = ["paused", "pausing", "stopping"].includes(String(run.status || "")) ? "warn" : "good";
    host.innerHTML = '<div class="card" style="border-left:4px solid var(--accent);margin-bottom:16px">' +
      '<div class="section-head"><h3><span class="dot ' + liveCls + '"></span> Run in progress</h3><p>Updates automatically every few seconds</p></div>' +
      '<p style="margin:0;color:var(--muted)">' + esc(bits.join(" | ") || "Waiting for the first attempt to finish") + '</p></div>';
  }

  function stopLive() {
    if (state.timer) {
      clearInterval(state.timer);
      state.timer = null;
    }
  }

  function dataSignature(data) {
    return (data.runs || []).map((item) => [
      item.id,
      item.status,
      item.updated_at,
      (item.overall || {}).tasks_achieved,
      (item.overall || {}).tasks_total,
      (item.overall || {}).flag_count,
      (item.overall || {}).flag_count_found,
      (item.overall || {}).finding_count,
      (item.overall || {}).time_s,
      (item.live || {}).k,
      (item.live || {}).status,
      (item.overall || {}).score_state
    ].join("|")).join("~");
  }

  async function refreshNow() {
    if (state.livePaused) return;
    try {
      const response = await fetch("dashboard.json?ts=" + Date.now(), { cache: "no-store" });
      if (!response.ok) throw new Error("no live json");
      const data = await response.json();
      const keep = state.currentId;
      const signature = dataSignature(data);
      if (signature === state.signature && runById(keep)) return;
      state.signature = signature;
      state.data = data;
      if (!runById(keep)) {
        state.currentId = data.currentRunId || ((data.runs || [])[0] || {}).id || "";
      }
      render();
    } catch (err) {
      // Keep the last good snapshot. A transient write must not reload the page.
    }
  }

  function startLive() {
    stopLive();
    if (state.livePaused) return;
    const anyLive = (state.data.runs || []).some((run) => isLive(run));
    const delay = anyLive ? 1500 : 3000;
    state.timer = setInterval(async () => {
      if (document.hidden) return;
      await refreshNow();
      startLive();
    }, delay);
  }

  function captureDetailState() {
    const stateMap = new Map();
    document.querySelectorAll("details[data-key]").forEach((item) => {
      stateMap.set(item.getAttribute("data-key"), item.open);
    });
    return stateMap;
  }

  function restoreDetailState(stateMap) {
    if (!stateMap || !stateMap.size) return;
    document.querySelectorAll("details[data-key]").forEach((item) => {
      const key = item.getAttribute("data-key");
      if (stateMap.has(key)) item.open = stateMap.get(key);
    });
  }

  function render() {
    const detailState = captureDetailState();
    const run = current();
    syncRunSelect();
    header(run);
    liveBanner(run);
    kpis(run);
    if (state.tab === "tasks") flagScorecard(run);
    else if (state.tab === "runs") { runsTable(); runComparisonCharts(); perKComparison(); }
    else if (state.tab === "updates") { harnessUpdates(run); workspaceUpdates(run); }
    else overview(run);
    restoreDetailState(detailState);
  }

  function selectRun(id) {
    if (!runById(id)) return;
    state.currentId = id;
    try { localStorage.setItem("hbench.current", id); } catch (err) {}
    render();
  }

  function setupTabs() {
    const tabs = Array.from(document.querySelectorAll(".tab"));
    function activate(tab) {
      state.tab = tab.getAttribute("data-tab");
      tabs.forEach((item) => {
        const active = item === tab;
        item.setAttribute("aria-selected", active ? "true" : "false");
        const panel = document.getElementById(item.getAttribute("aria-controls"));
        if (panel) panel.hidden = !active;
      });
      render();
    }
    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => activate(tab));
      tab.addEventListener("keydown", (event) => {
        let next = null;
        if (event.key === "ArrowRight") next = tabs[(index + 1) % tabs.length];
        if (event.key === "ArrowLeft") next = tabs[(index - 1 + tabs.length) % tabs.length];
        if (event.key === "Home") next = tabs[0];
        if (event.key === "End") next = tabs[tabs.length - 1];
        if (next) { event.preventDefault(); next.focus(); activate(next); }
      });
    });
  }

  function setupLiveToggle() {
    const button = document.getElementById("liveToggle");
    if (!button) return;
    button.setAttribute("aria-pressed", state.livePaused ? "true" : "false");
    button.textContent = state.livePaused ? "Live paused" : "Live";
    button.addEventListener("click", () => {
      state.livePaused = !state.livePaused;
      button.setAttribute("aria-pressed", state.livePaused ? "true" : "false");
      button.textContent = state.livePaused ? "Live paused" : "Live";
      if (state.livePaused) stopLive(); else startLive();
    });
  }

  function setupTheme() {
    let saved = "";
    try { saved = localStorage.getItem("hbench.theme") || ""; } catch (err) {}
    if (saved) document.documentElement.setAttribute("data-theme", saved);
    const button = document.getElementById("themeBtn");
    if (!button) return;
    button.addEventListener("click", () => {
      const currentTheme = document.documentElement.getAttribute("data-theme");
      const next = currentTheme === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("hbench.theme", next); } catch (err) {}
    });
  }

  function init(data) {
    state.data = data || { runs: [] };
    let saved = "";
    try { saved = localStorage.getItem("hbench.current") || ""; } catch (err) {}
    state.currentId = (saved && runById(saved) ? saved : "") ||
      data.currentRunId || ((data.runs || [])[0] || {}).id || "";
    syncRunSelect();
    const select = document.getElementById("runSelect");
    if (select) {
      select.addEventListener("change", () => selectRun(select.value));
    }
    const reload = document.getElementById("reloadBtn");
    if (reload) reload.addEventListener("click", () => window.location.reload());
    const deleteAll = document.getElementById("deleteCompleted");
    if (deleteAll) deleteAll.addEventListener("click", deleteCompleted);
    const stopAll = document.getElementById("stopAllRuns");
    if (stopAll) stopAll.addEventListener("click", stopAllRuns);
    setupTabs();
    setupTheme();
    setupLiveToggle();
    const selectAllUpdates = document.getElementById("selectAllUpdates");
    if (selectAllUpdates) {
      selectAllUpdates.addEventListener("click", () => {
        document.querySelectorAll("#harnessUpdates input[data-update-id]").forEach((item) => { item.checked = true; });
      });
    }
    const submitUpdates = document.getElementById("submitUpdates");
    if (submitUpdates) submitUpdates.addEventListener("click", submitSelectedUpdates);
    const continueK = document.getElementById("continueK");
    if (continueK) {
      continueK.addEventListener("click", () => {
        const run = current();
        if (run) controlRun(run.id, "resume");
      });
    }
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refreshNow();
    });
    window.addEventListener("focus", () => { refreshNow(); });
    render();
    startLive();
  }

  window.HBenchDashboard = { init: init };
})();
