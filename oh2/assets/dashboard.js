"use strict";

/* ---------- Sample data ---------- */

let RUNS = [];


/* ---------- Helpers ---------- */

const $ = (sel, root) => (root || document).querySelector(sel);
const $$ = (sel, root) => Array.prototype.slice.call((root || document).querySelectorAll(sel));

function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}
function score(value) {
  const n = Number(value);
  return isFinite(n) ? n.toFixed(1) : "0.0";
}
function int(value) {
  const n = Number(value);
  return isFinite(n) ? Math.round(n).toLocaleString("en-US") : "0";
}
function compact(value) {
  const n = Number(value) || 0;
  if (n >= 1000000) return (n / 1000000).toFixed(2) + "M";
  if (n >= 1000) return (n / 1000).toFixed(1) + "k";
  return String(Math.round(n));
}
function dur(seconds) {
  const s = Math.max(0, Number(seconds) || 0);
  if (s < 60) return Math.round(s) + "s";
  if (s >= 3600) {
    const h = Math.floor(s / 3600);
    const m = Math.round((s % 3600) / 60);
    return h + "h " + m + "m";
  }
  const m = Math.floor(s / 60);
  const r = Math.round(s % 60);
  return m + "m " + r + "s";
}
function stamp(iso) {
  if (!iso) return "in progress";
  return String(iso).slice(0, 16).replace("T", " ") + " UTC";
}
function clamp(value) {
  return Math.max(0, Math.min(100, Number(value) || 0));
}
function roundFlagCount(row) {
  if (Array.isArray(row.flags)) return row.flags.length;
  return Number(row.flags || row.flag_count || 0);
}
function acceptedFlagCount(row) {
  const item = row || {};
  const value = item.accepted_delivered != null
    ? Number(item.accepted_delivered)
    : (Array.isArray(item.accepted_flags) ? item.accepted_flags.length : roundFlagCount(item));
  const target = Number(item.flag_target || 0);
  return target > 0 ? Math.min(value, target) : value;
}
function listValue(value) {
  if (Array.isArray(value)) return value.filter((item) => item !== "" && item != null);
  if (value == null || value === "") return [];
  return [value];
}
function roleText(row) {
  const roles = listValue(row.role);
  return roles.length ? roles.join(", ") : "-";
}
function roleShort(row) {
  const roles = listValue(row.role);
  const role = roles.length ? String(roles[0]) : "";
  if (role === "first-improvement") return "first";
  if (role === "improvement") return "improve";
  return role || "-";
}
function harnessText(row) {
  const sources = listValue(row.harness_from);
  let text = sources.length ? sources.join(", ") : "project-base";
  const fromK = listValue(row.harness_from_k);
  if (fromK.length) text += " k" + fromK.join("/k");
  const adopted = listValue(row.adopted_from).slice().sort((a, b) => Number(a) - Number(b));
  if (adopted.length) text += " + " + adopted.map((k) => "k" + k).join(", ");
  return text;
}
function probeText(row) {
  const probes = row.probe_scores || [];
  return probes.length ? probes.map(score).join(" / ") : "-";
}
function probeSummary(row) {
  const probes = (row.probe_scores || []).map(Number).filter((v) => isFinite(v));
  if (!probes.length) return "-";
  const lo = Math.min.apply(null, probes), hi = Math.max.apply(null, probes);
  if (lo === hi) return score(lo) + (probes.length > 1 ? " x" + probes.length : "");
  return score(lo) + "-" + score(hi) + (probes.length > 2 ? " x" + probes.length : "");
}
function confirmBadge(row, short) {
  if (row.confirm_score == null) return '<span class="badge pending">pending</span>';
  const label = short ? score(row.confirm_score) : "confirm " + score(row.confirm_score);
  return '<span class="badge ' + (row.confirmed ? "good" : "warn") + '">' + label + "</span>";
}
function statusClass(status) {
  if (status === "complete" || status === "completed") return "complete";
  if (status === "running" || status === "preparing" || status === "paused") return "running";
  if (status === "failed" || status === "cancelled") return "failed";
  return "stopped";
}
function band(value) {
  const n = Number(value);
  if (!isFinite(n)) return "h0";
  if (n >= 85) return "h4";
  if (n >= 70) return "h3";
  if (n >= 50) return "h2";
  if (n > 0) return "h1";
  return "h0";
}

function sparkline(values, extra) {
  const rows = (values || []).filter((v) => isFinite(Number(v)));
  const cls = "spark" + (extra || "");
  if (!rows.length) {
    return '<svg class="' + cls + '" viewBox="0 0 96 24" aria-hidden="true" focusable="false">' +
      '<line x1="3" y1="18" x2="93" y2="18" stroke="currentColor" stroke-width="1.2" stroke-dasharray="3 3" opacity=".5"/>' +
      "</svg>";
  }
  const xs = rows.map((v, i) => rows.length === 1 ? 48 : 3 + (i * 90) / (rows.length - 1));
  const ys = rows.map((v) => 20 - (clamp(v) / 100) * 16);
  const points = xs.map((x, i) => x.toFixed(1) + "," + ys[i].toFixed(1)).join(" ");
  const last = xs.length - 1;
  return '<svg class="' + cls + '" viewBox="0 0 96 24" aria-hidden="true" focusable="false">' +
    '<polyline points="' + points + '" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>' +
    '<circle cx="' + xs[last].toFixed(1) + '" cy="' + ys[last].toFixed(1) + '" r="2" fill="currentColor"/>' +
    "</svg>";
}

function emptyChart(text, compact) {
  const W = chartWidth(520);
  const H = compact ? 140 : 200;
  return '<svg class="' + (compact ? "compact-chart" : "") + '" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="' + esc(text) + '">' +
    '<text x="' + (W / 2) + '" y="' + (H / 2 + 4) + '" text-anchor="middle" class="empty-text">' + esc(text) + "</text></svg>";
}

function chartWidth(preferred) {
  if (window.innerWidth > 1360) return preferred || 720;
  const main = document.getElementById("main");
  const available = main ? main.clientWidth - 52 : window.innerWidth - 52;
  return Math.max(300, Math.min(980, available));
}

/* ---------- Charts ---------- */

function trendChart(rows) {
  const data = (rows || []).filter(Boolean);
  if (!data.length) return emptyChart("No rounds recorded yet");
  const W = chartWidth(720), H = 300, L = 42, R = 16, T = 20, B = 32;
  const iw = W - L - R, ih = H - T - B;
  const x = (i) => data.length === 1 ? L + iw / 2 : L + (i * iw) / (data.length - 1);
  const y = (v) => T + ih - (clamp(v) / 100) * ih;
  const desc = "Adopted score by round. " + data.map((r) => "k" + r.k + " " + score(r.score)).join(", ") + ". Confirmation probe " +
    (data.some((r) => r.confirm_score == null) ? "is pending in at least one round." : "is present in every round.");
  let out = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Score per k with probe and confirmation scores">' +
    "<title>Adopted score, probe scores, and confirmation score per k</title><desc>" + esc(desc) + "</desc>";
  [0, 25, 50, 75, 100].forEach((tick) => {
    const yy = y(tick).toFixed(1);
    out += '<line class="gridline" x1="' + L + '" x2="' + (W - R) + '" y1="' + yy + '" y2="' + yy + '"/>';
    out += '<text x="' + (L - 7) + '" y="' + (Number(yy) + 3.5).toFixed(1) + '" text-anchor="end">' + tick + "</text>";
  });
  out += '<line class="axis" x1="' + L + '" x2="' + (W - R) + '" y1="' + (T + ih) + '" y2="' + (T + ih) + '"/>';
  data.forEach((r, i) => {
    (r.probe_scores || []).forEach((p) => {
      out += '<circle class="probe" cx="' + x(i).toFixed(1) + '" cy="' + y(p).toFixed(1) + '" r="2.6">' +
        "<title>k" + r.k + " probe: " + score(p) + "</title></circle>";
    });
  });
  const pts = data.map((r, i) => x(i).toFixed(1) + "," + y(r.score).toFixed(1));
  out += '<polygon class="area" points="' + x(0).toFixed(1) + "," + (T + ih) + " " + pts.join(" ") + " " +
    x(data.length - 1).toFixed(1) + "," + (T + ih) + '"/>';
  out += '<polyline class="series" points="' + pts.join(" ") + '"/>';
  data.forEach((r, i) => {
    const cx = x(i).toFixed(1), cy = y(r.score).toFixed(1);
    out += '<circle class="point" cx="' + cx + '" cy="' + cy + '" r="4">' +
      "<title>k" + r.k + " adopted score: " + score(r.score) + "</title></circle>";
    out += '<text class="val" x="' + cx + '" y="' + (Number(cy) - 8).toFixed(1) + '" text-anchor="middle">' + score(r.score) + "</text>";
    if (r.confirm_score != null) {
      const dy = y(r.confirm_score);
      out += '<path class="confirm" d="M ' + cx + " " + (dy - 4.5).toFixed(1) + " L " + (Number(cx) + 4.5).toFixed(1) + " " + dy.toFixed(1) +
        " L " + cx + " " + (dy + 4.5).toFixed(1) + " L " + (Number(cx) - 4.5).toFixed(1) + " " + dy.toFixed(1) + ' Z">' +
        "<title>k" + r.k + " confirmation: " + score(r.confirm_score) + (r.confirmed ? " confirmed" : " not confirmed") + "</title></path>";
    } else {
      const pendingAnchor = data.length === 1 ? "middle" : i === 0 ? "start" : i === data.length - 1 ? "end" : "middle";
      out += '<text class="pending-label" x="' + cx + '" y="' + (T - 6) + '" text-anchor="' + pendingAnchor + '">pending</text>';
    }
    out += '<text x="' + cx + '" y="' + (H - 10) + '" text-anchor="middle">k' + esc(r.k) + "</text>";
  });
  return out + "</svg>";
}

function topBarPath(x, y, w, h, radius) {
  const height = Math.max(0, Number(h) || 0);
  if (height <= 0 || w <= 0) return "";
  const r = Math.max(0, Math.min(radius, w / 2, height));
  const x2 = x + w;
  const y2 = y + height;
  if (r <= 0.1) {
    return "M" + x.toFixed(1) + " " + y.toFixed(1) +
      " h" + w.toFixed(1) + " v" + height.toFixed(1) + " h" + (-w).toFixed(1) + " Z";
  }
  return "M" + x.toFixed(1) + " " + y2.toFixed(1) +
    " V" + (y + r).toFixed(1) +
    " Q" + x.toFixed(1) + " " + y.toFixed(1) + " " + (x + r).toFixed(1) + " " + y.toFixed(1) +
    " H" + (x2 - r).toFixed(1) +
    " Q" + x2.toFixed(1) + " " + y.toFixed(1) + " " + x2.toFixed(1) + " " + (y + r).toFixed(1) +
    " V" + y2.toFixed(1) + " Z";
}

function findingsChart(rows) {
  const data = (rows || []).filter(Boolean);
  if (!data.length) return emptyChart("No rounds recorded yet", true);
  const W = chartWidth(720), H = 300, L = 42, R = 16, T = 20, B = 32;
  const iw = W - L - R, ih = H - T - B;
  const uniqueOf = (r) => {
    if (Number(r.k) === 0) return 0;
    return Number(r.unique_finding_count != null ? r.unique_finding_count : (r.new_findings || 0));
  };
  const normalOf = (r) => {
    if (r.normal_finding_count != null) return Number(r.normal_finding_count) || 0;
    const total = Number(r.finding_total != null ? r.finding_total : 0);
    return Math.max(0, total - uniqueOf(r));
  };
  const flagBased = data.some((r) => Number(r.flag_target || 0) > 0);
  const valueOf = (r) => (flagBased ? acceptedFlagCount(r) : normalOf(r) + uniqueOf(r));
  const top = Math.max(1, Math.max.apply(null, data.map(valueOf)));
  const yMax = top <= 4 ? 4 : Math.ceil(top / 2) * 2;
  const y = (v) => T + ih - (Math.max(0, Number(v) || 0) / yMax) * ih;
  const slot = iw / data.length;
  const barW = Math.max(12, Math.min(44, slot * 0.4));
  const baseY = y(0);
  let out = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' +
    (flagBased ? "Accepted flags per k" : "Normal and unique findings per k") + '">' +
    "<title>" + (flagBased ? "Accepted flags per k" : "Normal and unique findings per k") + "</title><desc>" +
    (flagBased
      ? "The bar for each round is the accepted flag count, capped at the task flag target."
      : "Baseline findings are normal. In later rounds, findings seen earlier stay normal and only findings new to that round are unique.") +
    "</desc>";
  [0, yMax / 2, yMax].forEach((tick) => {
    const yy = y(tick).toFixed(1);
    out += '<line class="gridline" x1="' + L + '" x2="' + (W - R) + '" y1="' + yy + '" y2="' + yy + '"/>';
    out += '<text x="' + (L - 7) + '" y="' + (Number(yy) + 3.5).toFixed(1) + '" text-anchor="end">' + Math.round(tick) + "</text>";
  });
  out += '<line class="axis" x1="' + L + '" x2="' + (W - R) + '" y1="' + (T + ih) + '" y2="' + (T + ih) + '"/>';
  data.forEach((r, i) => {
    const cx = L + slot * (i + 0.5);
    const x0 = cx - barW / 2;
    const value = valueOf(r);
    if (flagBased) {
      if (value > 0) {
        out += '<path class="bar-new" d="' + topBarPath(x0, y(value), barW, baseY - y(value), 3.5) + '">' +
          "<title>k" + r.k + " accepted flags: " + value + (Number(r.flag_target || 0) ? " of " + int(r.flag_target) : "") + "</title></path>";
        out += '<text class="val" x="' + cx.toFixed(1) + '" y="' + (y(value) - 7).toFixed(1) + '" text-anchor="middle">' + value + "</text>";
      }
    } else {
      const normal = normalOf(r), unique = uniqueOf(r);
      const yNormal = y(normal), yAll = y(normal + unique);
      if (normal > 0) {
        if (unique > 0) {
          out += '<rect class="bar-refined" x="' + x0.toFixed(1) + '" y="' + yNormal.toFixed(1) + '" width="' + barW.toFixed(1) +
            '" height="' + Math.max(0, baseY - yNormal).toFixed(1) + '">' +
            "<title>k" + r.k + " normal findings: " + normal + "</title></rect>";
        } else {
          out += '<path class="bar-refined" d="' + topBarPath(x0, yNormal, barW, baseY - yNormal, 3.5) + '">' +
            "<title>k" + r.k + " normal findings: " + normal + "</title></path>";
        }
      }
      if (unique > 0) {
        out += '<path class="bar-new" d="' + topBarPath(x0, yAll, barW, yNormal - yAll, 3.5) + '">' +
          "<title>k" + r.k + " unique findings: " + unique + "</title></path>";
      }
      if (normal + unique > 0) {
        out += '<text class="val" x="' + cx.toFixed(1) + '" y="' + (yAll - 7).toFixed(1) + '" text-anchor="middle">' + (normal + unique) + "</text>";
      }
    }
    out += '<text x="' + cx.toFixed(1) + '" y="' + (H - 10) + '" text-anchor="middle">k' + esc(r.k) + "</text>";
  });
  return out + "</svg>";
}

function probeChart(rows) {
  const data = (rows || []).filter(Boolean);
  const any = data.some((r) => (r.probe_scores || []).length || r.confirm_score != null);
  if (!data.length || !any) return emptyChart("No probe or confirmation data yet");
  const W = chartWidth(720), H = 300, L = 46, R = 20, T = 26, B = 48;
  const iw = W - L - R, ih = H - T - B;
  const slot = iw / data.length;
  const x = (i) => L + slot * (i + 0.5);
  const y = (v) => T + ih - (clamp(v) / 100) * ih;
  const kY = H - 24;
  const statusY = H - 7;
  let out = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Probe spread and confirmation score per k">' +
    "<title>Probe spread and confirmation score per k</title><desc>Each bucket shows the full probe range, one dot per probe, and the confirmation score or pending status below the round label.</desc>";
  [0, 25, 50, 75, 100].forEach((tick) => {
    const yy = y(tick).toFixed(1);
    out += '<line class="gridline" x1="' + L + '" x2="' + (W - R) + '" y1="' + yy + '" y2="' + yy + '"/>';
    out += '<text x="' + (L - 8) + '" y="' + (Number(yy) + 3.5).toFixed(1) + '" text-anchor="end">' + tick + "</text>";
  });
  out += '<line class="axis" x1="' + L + '" x2="' + (W - R) + '" y1="' + (T + ih) + '" y2="' + (T + ih) + '"/>';
  data.forEach((r, i) => {
    const cx = x(i);
    const probes = (r.probe_scores || []).map(Number).filter((v) => isFinite(v));
    if (probes.length) {
      const lo = Math.min.apply(null, probes), hi = Math.max.apply(null, probes);
      let topY = y(hi), bottomY = y(lo);
      // Keep a visible range line even when every probe scored the same.
      if (bottomY - topY < 9) {
        const midY = (topY + bottomY) / 2;
        topY = midY - 4.5;
        bottomY = midY + 4.5;
      }
      out += '<line class="range" x1="' + cx.toFixed(1) + '" x2="' + cx.toFixed(1) + '" y1="' + topY.toFixed(1) + '" y2="' + bottomY.toFixed(1) + '"/>';
      const counts = {};
      probes.forEach((p) => {
        const key = score(p);
        counts[key] = (counts[key] || 0) + 1;
      });
      const seen = {};
      probes.forEach((p) => {
        const key = score(p);
        const index = seen[key] || 0;
        seen[key] = index + 1;
        const count = counts[key];
        const offset = count === 1 ? 0 : (index - (count - 1) / 2) * 7;
        out += '<circle class="probe" cx="' + (cx + offset).toFixed(1) + '" cy="' + y(p).toFixed(1) + '" r="3.2">' +
          "<title>k" + r.k + " probe: " + key + "</title></circle>";
      });
      if (W >= 480) {
        const midY = (topY + bottomY) / 2;
        out += '<text class="val range-label" x="' + (cx + 13).toFixed(1) + '" y="' + (midY + 3).toFixed(1) + '" text-anchor="start">' + score(lo) + "-" + score(hi) + "</text>";
      }
    }
    if (r.confirm_score != null) {
      const dy = y(r.confirm_score);
      out += '<path class="confirm" d="M ' + cx.toFixed(1) + " " + (dy - 4.5).toFixed(1) + " L " + (Number(cx) + 4.5).toFixed(1) + " " + dy.toFixed(1) +
        " L " + cx.toFixed(1) + " " + (dy + 4.5).toFixed(1) + " L " + (Number(cx) - 4.5).toFixed(1) + " " + dy.toFixed(1) + ' Z">' +
        "<title>k" + r.k + " confirmation: " + score(r.confirm_score) + (r.confirmed ? " confirmed" : " rejected") + "</title></path>";
    }
    out += '<text x="' + cx.toFixed(1) + '" y="' + kY + '" text-anchor="middle">k' + esc(r.k) + "</text>";
    if (r.confirm_score != null) {
      out += '<text class="confirm-label" x="' + cx.toFixed(1) + '" y="' + statusY + '" text-anchor="middle">confirm ' + score(r.confirm_score) + "</text>";
    } else {
      out += '<text class="pending-label" x="' + cx.toFixed(1) + '" y="' + statusY + '" text-anchor="middle">pending</text>';
    }
  });
  return out + "</svg>";
}

function efficiencyChart(rows) {
  const data = (rows || []).filter(Boolean);
  if (!data.length) return emptyChart("No rounds recorded yet", true);
  const effOf = (r) => {
    const state = r.token_efficiency_state;
    if (state && state !== "ok") return null;
    const value = Number(r.token_efficiency);
    if (!isFinite(value)) return null;
    // Legacy rows without a state used 0 to mean "no accomplished task".
    if (!state && value <= 0) return null;
    return Math.max(0, Math.min(100, value));
  };
  const points = data.map((row, index) => ({row: row, index: index, value: effOf(row)}));
  const valid = points.filter((point) => point.value != null);
  if (!valid.length) return emptyChart("No token efficiency recorded yet", true);
  const W = chartWidth(520), H = 200, L = 42, R = 18, T = 38, B = 34;
  const iw = W - L - R, ih = H - T - B;
  const peak = Math.max.apply(null, valid.map((point) => point.value).concat([1]));
  const maxVal = Math.max(10, Math.min(100, Math.ceil(peak / 10) * 10));
  const x = (i) => data.length === 1 ? L + iw / 2 : L + (i * iw) / (data.length - 1);
  const y = (v) => T + ih - (Math.max(0, Math.min(maxVal, Number(v) || 0)) / maxVal) * ih;
  const baseY = T + ih;
  const missingY = baseY - 16;
  const ticks = [0, maxVal / 2, maxVal];
  const tickText = (tick) => Number.isInteger(tick) ? String(tick) : tick.toFixed(1);
  let out = '<svg class="compact-chart" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Token efficiency per k">' +
    "<title>Token efficiency per k</title><desc>Token efficiency on a zero to " + Math.round(maxVal) + " scale. Higher means fewer tokens per accomplished task. Dashed muted markers show rounds without an accomplished task and connect into the first measured round.</desc>";
  ticks.forEach((tick) => {
    const yy = y(tick).toFixed(1);
    out += '<line class="gridline" x1="' + L + '" x2="' + (W - R) + '" y1="' + yy + '" y2="' + yy + '"/>';
    out += '<text x="' + (L - 7) + '" y="' + (Number(yy) + 3.5).toFixed(1) + '" text-anchor="end">' + tickText(tick) + "</text>";
  });
  out += '<line class="axis" x1="' + L + '" x2="' + (W - R) + '" y1="' + baseY.toFixed(1) + '" y2="' + baseY.toFixed(1) + '"/>';
  const segments = [];
  let current = [];
  points.forEach((point) => {
    if (point.value == null) {
      if (current.length) segments.push(current);
      current = [];
      return;
    }
    current.push(point);
  });
  if (current.length) segments.push(current);
  segments.forEach((segment) => {
    if (segment.length < 2) return;
    const pts = segment.map((point) => x(point.index).toFixed(1) + "," + y(point.value).toFixed(1));
    out += '<polygon class="area" points="' + x(segment[0].index).toFixed(1) + "," + baseY.toFixed(1) + " " +
      pts.join(" ") + " " + x(segment[segment.length - 1].index).toFixed(1) + "," + baseY.toFixed(1) + '"/>';
    out += '<polyline class="series" points="' + pts.join(" ") + '"/>';
  });
  let missIndex = 0;
  while (missIndex < points.length) {
    if (points[missIndex].value != null) {
      missIndex += 1;
      continue;
    }
    let end = missIndex;
    while (end + 1 < points.length && points[end + 1].value == null) end += 1;
    const chain = [];
    if (missIndex > 0) chain.push(points[missIndex - 1]);
    for (let index = missIndex; index <= end; index += 1) chain.push(points[index]);
    if (end + 1 < points.length) chain.push(points[end + 1]);
    if (chain.length >= 2) {
      const pts = chain.map((point) =>
        x(point.index).toFixed(1) + "," + (point.value == null ? missingY : y(point.value)).toFixed(1)
      );
      out += '<polyline class="series-missing" points="' + pts.join(" ") + '"/>';
    }
    missIndex = end + 1;
  }
  points.forEach((point) => {
    const cx = x(point.index).toFixed(1);
    if (point.value == null) {
      out += '<circle class="point-missing" cx="' + cx + '" cy="' + missingY.toFixed(1) + '" r="3">' +
        "<title>k" + point.row.k + " no accomplished task</title></circle>";
      out += '<text class="na-label" x="' + cx + '" y="' + (missingY - 8).toFixed(1) + '" text-anchor="middle">n/a</text>';
    } else {
      const cy = y(point.value).toFixed(1);
      const perTask = Number(point.row.tokens_per_achieved_task || 0);
      const detail = perTask ? compact(perTask) + " tokens per accomplished task" : "tokens per accomplished task not recorded";
      const raw = Number(point.row.token_efficiency_raw != null ? point.row.token_efficiency_raw : point.value);
      const capNote = isFinite(raw) && raw > point.value + 0.05 ? " (capped from " + score(raw) + ")" : "";
      out += '<circle class="point" cx="' + cx + '" cy="' + cy + '" r="3.6">' +
        "<title>k" + point.row.k + " token efficiency: " + score(point.value) + capNote + " | " + detail + "</title></circle>";
      out += '<text class="val" x="' + cx + '" y="' + (Number(cy) - 8).toFixed(1) + '" text-anchor="middle">' + score(point.value) + "</text>";
    }
    out += '<text x="' + cx + '" y="' + (H - 10) + '" text-anchor="middle">k' + esc(point.row.k) + "</text>";
  });
  return out + "</svg>";
}

/* ---------- State and views ---------- */

const state = {runId: "", tab: "overview", taskId: "", focusK: null, query: ""};

function currentRun() {
  return RUNS.find((run) => run.id === state.runId) || RUNS[0];
}
function selectedTask(run) {
  const tasks = (run && run.tasks) || [];
  return tasks.find((task) => task.task_id === state.taskId) || tasks[0] || null;
}
function updateItems(run) {
  const perK = (run.overall && run.overall.per_k) || [];
  const edits = perK.reduce((n, row) => n + ((row.edits || []).length), 0);
  const ws = (((run.workspace_updates || {}).updates) || []).length;
  return edits + ws;
}
function statusPill(run) {
  const cls = statusClass(run.status);
  return '<span class="pill ' + cls + '"><span class="pdot" aria-hidden="true"></span>' + esc(String(run.status || "unknown").replace(/_/g, " ")) + "</span>";
}

function renderSidebar() {
  const list = $("#runList");
  const query = state.query.trim().toLowerCase();
  const matched = RUNS.filter((run) => {
    if (!query) return true;
    return [run.domain, run.target, run.model, run.id, run.domain_id, run.standard_name]
      .join(" ").toLowerCase().indexOf(query) >= 0;
  });
  $("#runCount").textContent = query ? matched.length + " of " + RUNS.length + " runs" : RUNS.length + " runs";
  if (!matched.length) {
    list.innerHTML = '<div class="sidebar-empty">No run matches this filter.</div>';
    return;
  }
  list.innerHTML = matched.map((run) => {
    const perK = (run.overall && run.overall.per_k) || [];
    const selected = run.id === state.runId;
    const values = perK.map((row) => row.score);
    const meta = run.status + " | k " + run.k + " | " + perK.length + " rounds";
    return '<button type="button" class="run" data-run="' + esc(run.id) + '" aria-current="' + (selected ? "true" : "false") + '" tabindex="0">' +
      '<span class="run-top"><span class="run-dot ' + statusClass(run.status) + '" aria-hidden="true"></span>' +
      '<span class="run-name">' + esc(run.domain) + '</span>' +
      '<span class="run-score">' + score(run.overall.avg_score) + "</span></span>" +
      '<span class="run-target">' + esc(run.target) + "</span>" +
      '<span class="run-bottom">' + sparkline(values) + '<span class="run-meta">' + esc(meta) + "</span></span>" +
      "</button>";
  }).join("");
}

function renderHead() {
  const run = currentRun();
  const overall = run.overall || {};
  const perK = overall.per_k || [];
  const provisional = run.status === "running" || overall.score_state === "provisional";
  const model = run.model || "model not detected";
  $("#headTop").innerHTML =
    '<div class="identity">' +
      '<div class="eyebrow-row">' + statusPill(run) + '<span class="run-id">' + esc(run.id) + "</span></div>" +
      "<h1>" + esc(run.domain) + "</h1>" +
      '<p class="meta"><span class="mono">' + esc(run.target) + "</span>" +
      '<span class="sep">|</span><span>' + esc(model) + "</span>" +
      '<span class="sep">|</span><span>k ' + esc(run.k) + "</span>" +
      '<span class="sep">|</span><span>' + esc(run.standard_name || "standard not set") + "</span>" +
      '<span class="sep">|</span><span>' + esc(stamp(run.created_at)) + "</span></p>" +
      '<div class="run-admin">' +
        (["running", "preparing", "ready", "queued", "resuming", "paused", "pausing", "stopping"].indexOf(String(run.status || "")) >= 0
          ? '<button class="btn small danger" type="button" data-run-admin="stop" data-run-id="' + esc(run.id) + '">Stop run</button>'
          : "") +
        '<button class="btn small danger" type="button" data-run-admin="delete" data-run-id="' + esc(run.id) + '">Delete run</button>' +
      "</div>" +
    "</div>" +
    '<div class="hero">' +
      '<div class="hero-label">Capability score</div>' +
      '<div class="hero-line"><span class="hero-value">' + score(overall.avg_score) + '</span><span class="hero-den">/100</span></div>' +
      '<div class="hero-sub">weighted ' + score((overall.scorecard || {}).total_score) + " | " + (provisional ? "provisional" : "final") + "</div>" +
    "</div>";
  const tabs = {overview: "overview", tasks: "tasks", flags: "flags", perk: "perk", activity: "activity", updates: "updates"};
  Object.keys(tabs).forEach((key) => {
    const tab = $("#tab-" + key);
    const active = key === state.tab;
    tab.setAttribute("aria-selected", active ? "true" : "false");
    tab.setAttribute("tabindex", active ? "0" : "-1");
  });
  $("#count-tasks").textContent = (run.tasks || []).length;
  let flagCount = Number((run.overall || {}).flag_count || 0);
  if (!flagCount) {
    const seenFlags = new Set();
    (run.tasks || []).forEach((task) => (task.flags || []).forEach((flag) => seenFlags.add(flag)));
    flagCount = seenFlags.size;
  }
  $("#count-flags").textContent = flagCount;
  $("#count-perk").textContent = perK.length;
  $("#count-activity").textContent = activityView(run).trace.length;
  $("#count-updates").textContent = updateItems(run);
}

function kpiCard(label, value, sub) {
  return '<article class="kpi"><span class="kpi-label">' + esc(label) + '</span><span class="kpi-value">' + value +
    '</span><span class="kpi-sub">' + esc(sub) + "</span></article>";
}

function overviewHTML(run) {
  const o = run.overall || {};
  const perK = o.per_k || [];
  const sc = o.scorecard || {};
  const eff = o.efficiency || {};
  const provisional = run.status === "running" || o.score_state === "provisional";
  const tasksSub = o.tasks_complete + " complete of " + o.tasks_total + " | " + score(o.avg_score) + " best " + score(o.best_score);
  const tokenSub = (eff.grade && eff.grade !== "n/a")
    ? "grade " + eff.grade + " | " + compact(eff.tokens_per_achieved_task) + " per achieved task"
    : "no token use recorded";
  const timeSub = perK.length ? perK.length + " rounds | " + dur(o.time_s / perK.length) + " average" : "no rounds recorded";
  const flagRun = Number(o.flag_target || 0) > 0;
  const findingsValue = flagRun
    ? int(o.accepted_flag_count != null ? o.accepted_flag_count : o.flag_count)
    : int(o.finding_count);
  const kpis =
    '<div class="kpis" aria-label="Run key metrics">' +
      kpiCard("Capability", score(o.avg_score), provisional ? "provisional | scoring still open" : "final strict score") +
      kpiCard("Tasks achieved", int(o.tasks_achieved) + '<small>/ ' + int(o.tasks_total) + "</small>", o.tasks_complete + " complete | " + int(o.tasks_total - o.tasks_achieved) + " short") +
      kpiCard(flagRun ? "Accepted flags" : "Findings", findingsValue, int(o.accepted_flag_count != null ? o.accepted_flag_count : o.flag_count) + (Number(o.flag_target || 0) ? "/" + int(o.flag_target) : "") + " flags | " + int(o.extra_flag_count) + " extra") +
      kpiCard("Tokens", compact(o.tokens_total), tokenSub) +
      kpiCard("Agent time", dur(o.time_s), timeSub) +
    "</div>";

  const scoreRows = [
    ["Capability", "40%", sc.capability],
    ["Goal", "30%", sc.goal],
    ["Efficiency", "15%", sc.efficiency],
    ["Speed", "15%", sc.speed]
  ].map((row) =>
    '<div class="score-row"><span class="score-name">' + row[0] + " <span class=\"muted\">" + row[1] + "</span></span>" +
    '<span class="meter" aria-hidden="true"><span style="width:' + clamp(row[2]) + '%"></span></span>' +
    '<span class="val">' + score(row[2]) + "</span></div>"
  ).join("");

  const owasp = o.owasp || {};
  const codes = Object.keys(owasp).sort();
  const maxCov = Math.max(1, Math.max.apply(null, codes.map((code) => owasp[code]).concat([1])));
  const coverage = codes.length
    ? codes.map((code) =>
        '<div class="cov"><code>' + esc(code) + '</code><span class="meter" aria-hidden="true"><span style="width:' +
        Math.round((owasp[code] / maxCov) * 100) + '%"></span></span><span class="num">' + int(owasp[code]) + "</span></div>"
      ).join("")
    : '<div class="empty small">No mapped OWASP categories yet.</div>';

  const flagBars = perK.some((r) => Number(r.flag_target || 0) > 0);
  const facts =
    '<dl class="facts">' +
      "<dt>Standard</dt><dd>" + esc(run.standard_name || "-") + "</dd>" +
      "<dt>Engine</dt><dd>" + esc(run.engine || "-") + "</dd>" +
      "<dt>Mode</dt><dd>" + esc(run.mode || "-") + "</dd>" +
      "<dt>Requested</dt><dd>k " + esc(run.k) + " | " + esc(run.probes) + " probes</dd>" +
      "<dt>Recorded</dt><dd>" + perK.length + " rounds</dd>" +
      "<dt>Started</dt><dd>" + esc(stamp(run.created_at)) + "</dd>" +
      "<dt>Finished</dt><dd>" + esc(stamp(run.finished_at)) + "</dd>" +
      "<dt>Seed</dt><dd>" + esc(run.seed || "-") + "</dd>" +
      "<dt>Goal hint</dt><dd class=\"wrap\">" + esc(run.goal_hint || "none") + "</dd>" +
    "</dl>";

  return kpis +
    '<div class="chart-grid">' +
      '<div class="card"><div class="card-head"><h2>Score per k <span class="sub">adopted score, probe scores, confirmation</span></h2></div>' +
        '<div class="chart">' + trendChart(perK) + "</div>" +
        (perK.length ? '<div class="legend"><span><i></i>adopted score</span><span><i class="gray"></i>probe</span><span><i class="hollow"></i>confirmation</span><span><i class="dash"></i>pending</span></div>' : "") +
      "</div>" +
      '<div class="card"><div class="card-head"><h2>Findings per k <span class="sub">' +
        (flagBars ? "accepted flags per round, capped at the target" : "normal and unique findings") +
        '</span></h2></div>' +
        '<div class="chart">' + findingsChart(perK) + "</div>" +
        (perK.length ? '<div class="legend chart-bars">' +
          (flagBars ? '<span><i></i>accepted flags</span>' : '<span><i class="tint"></i>normal</span><span><i></i>unique</span>') +
          "</div>" : "") +
      "</div>" +
    "</div>" +
    '<div class="triple">' +
      '<div class="card"><div class="card-head"><h2>Score composition</h2></div><div class="score-rows">' + scoreRows + "</div>" +
        '<div class="total-line"><span>Weighted total</span><strong>' + score(sc.total_score) + "</strong></div>" +
        '<p class="footnote">40 / 30 / 15 / 15. Efficiency and speed use the strict 15k token and 60s references, so they stay low until a task is cheap and fast.</p>' +
      "</div>" +
      '<div class="card"><div class="card-head"><h2>Evidence and coverage</h2></div>' +
        '<div class="statrow"><div class="stat"><b>' + int(findingsValue) + '</b><span>' + (flagRun ? "accepted findings" : "findings") + '</span></div>' +
        '<div class="stat"><b>' + int(o.accepted_flag_count != null ? o.accepted_flag_count : o.flag_count) +
          (Number(o.flag_target || 0) ? '<small>/ ' + int(o.flag_target) + '</small>' : "") + '</b><span>flags accepted</span></div>' +
        '<div class="stat"><b>' + int(o.extra_flag_count) + '</b><span>extra flags</span></div>' +
        '<div class="stat"><b>' + int(o.refined_total) + '</b><span>refined</span></div>' +
        '<div class="stat"><b>' + score(o.improved_total) + '</b><span>points gained</span></div></div>' +
        '<div class="card-head" style="margin:0 0 4px"><h2>OWASP distribution</h2></div>' + coverage +
      "</div>" +
      '<div class="card"><div class="card-head"><h2>Run facts</h2></div>' + facts + "</div>" +
    "</div>";
}

function taskScorecard(task) {
  const card = task.scorecard || {};
  const values = [
    ["Capability", card.capability != null ? card.capability : task.best_score],
    ["Goal", card.goal != null ? card.goal : (task.achieved ? 100 : 0)],
    ["Efficiency", card.efficiency || 0],
    ["Speed", card.speed || 0]
  ];
  return values.map((row) =>
    '<div class="score-row"><span class="score-name">' + row[0] + '</span><span class="meter" aria-hidden="true"><span style="width:' +
    clamp(row[1]) + '%"></span></span><span class="val">' + score(row[1]) + "</span></div>"
  ).join("");
}

function taskInspector(run, task) {
  if (!task) return '<aside class="card inspector"><div class="empty">No task selected.</div></aside>';
  const rows = task.per_k || [];
  const perKTable = rows.length
    ? '<div class="table-wrap"><table class="small-table task-rounds compact-rounds"><caption class="sr-only">Round breakdown for ' + esc(task.title) + '</caption><thead><tr>' +
        "<th>k</th><th class=\"num\">Score</th><th>Role</th><th>Probes</th><th>Confirm</th><th class=\"num\">Unique</th><th class=\"num\">Rep</th><th class=\"num\">Flags</th>" +
      "</tr></thead><tbody>" +
      rows.map((row) =>
        '<tr class="' + (state.focusK === row.k ? "is-focus" : "") + '">' +
          '<td class="mono">k' + esc(row.k) + "</td>" +
          '<td class="num">' + score(row.score) + "</td>" +
          '<td>' + esc(roleShort(row)) + "</td>" +
          '<td class="mono">' + esc(probeSummary(row)) + "</td>" +
          "<td>" + confirmBadge(row, true) + "</td>" +
          '<td class="num">' + int(row.unique_new != null ? row.unique_new : row.new) + "</td>" +
          '<td class="num">' + int(row.repeat_count) + "</td>" +
          '<td class="mono">' + int(roundFlagCount(row)) + "</td>" +
        "</tr>"
      ).join("") + "</tbody></table></div>"
    : '<div class="empty small">No rounds recorded for this task.</div>';

  const flagHtml = (task.flags || []).length
    ? (task.flags || []).map((flag) => '<code class="flag">' + esc(flag) + "</code>").join("")
    : '<span class="muted">No flags on this task.</span>';

  const prompt = task.description
    ? '<div class="prompt-box"><span class="label">Task description</span><p style="margin:0">' + esc(task.description) + "</p></div>"
    : "";
  const objective = task.objective
    ? '<div class="prompt-box"><span class="label">Objective</span><p style="margin:0">' + esc(task.objective) + "</p></div>"
    : "";

  return '<aside class="card inspector" aria-label="Task detail">' +
    '<div class="eyebrow-row"><span class="badge ' + (task.mode === "goal" ? "accent" : "") + '">mode ' + esc(task.mode || "task") + "</span>" +
      '<span class="badge">kind ' + esc(task.kind || "task") + "</span>" +
      (task.achieved ? '<span class="badge good">achieved k' + esc(task.achieved_k) + "</span>" : '<span class="badge">not achieved</span>') +
    "</div>" +
    '<h2 data-inspector-title tabindex="-1">' + esc(task.title) + "</h2>" +
    '<div class="run-id">' + esc(task.task_id) + " | pass bar " + esc(task.min_score) + "</div>" +
    '<div class="score-line"><b>' + score(task.best_score) + "</b><span>best score | best k" + esc(rows.length ? task.best_k : "-") + "</span></div>" +
    '<div class="meter" aria-hidden="true"><span style="width:' + clamp(task.best_score) + '%"></span></div>' +
    (prompt || objective ? '<div class="ins-block"><h3>Task prompt</h3>' + prompt + objective + "</div>" : "") +
    '<div class="ins-block"><h3>Scorecard</h3><div class="score-rows">' + taskScorecard(task) + "</div></div>" +
    '<div class="ins-block"><h3>Rounds ' + (state.focusK != null ? "| focused on k" + esc(state.focusK) : "") + "</h3>" + perKTable + "</div>" +
    '<div class="ins-block"><h3>Flags</h3><div>' + flagHtml + "</div></div>" +
    ((task.notes || []).length ? '<div class="ins-block"><h3>Notes</h3><ul class="note-list">' + task.notes.map((note) => "<li>" + esc(note) + "</li>").join("") + "</ul></div>" : "") +
    "</aside>";
}

function findingCountsByTask(run) {
  const counts = {};
  ((run.overall || {}).findings || []).forEach((finding) => {
    (finding.tasks || []).forEach((taskId) => {
      counts[taskId] = (counts[taskId] || 0) + 1;
    });
  });
  return counts;
}

function tasksHTML(run) {
  const tasks = run.tasks || [];
  const task = selectedTask(run);
  const uniqueFindings = findingCountsByTask(run);
  if (!tasks.length) return '<div class="empty"><strong>No tasks in this run.</strong>Start a run with a domain, target, and goal hint.</div>';
  const table = '<div class="table-wrap"><table class="task-table"><caption class="sr-only">Tasks in ' + esc(run.domain) + '</caption><thead><tr>' +
    '<th>Task</th><th>Mode</th><th class="num">Best score</th><th class="num">Best k</th><th>Achieved</th><th class="num">Findings / flags</th><th>Trend</th>' +
    "</tr></thead><tbody>" +
    tasks.map((item) => {
      const rows = item.per_k || [];
      const selected = task && item.task_id === task.task_id;
      const findings = uniqueFindings[item.task_id] != null ? uniqueFindings[item.task_id] : item.new_total;
      return '<tr class="task-row ' + (selected ? "is-selected" : "") + '" data-task-row="' + esc(item.task_id) + '">' +
        '<td><button type="button" class="linkbtn" data-task="' + esc(item.task_id) + '">' + esc(item.title) + "</button>" +
          '<div class="task-id">' + esc(item.task_id) + " | " + esc(item.kind || "task") + "</div></td>" +
        '<td><span class="badge ' + (item.mode === "goal" ? "accent" : "") + '">' + esc(item.mode || "task") + "</span></td>" +
        '<td><div class="score-cell"><span class="meter" aria-hidden="true"><span style="width:' + clamp(item.best_score) + '%"></span></span><span class="score-num">' + score(item.best_score) + "</span></div></td>" +
        '<td class="num">' + (rows.length ? "k" + esc(item.best_k) : "-") + "</td>" +
        "<td>" + (item.achieved ? '<span class="badge good">k' + esc(item.achieved_k) + "</span>" : '<span class="badge">no</span>') + "</td>" +
        '<td class="num">' + int(findings) + " / " + int(item.accepted_flag_count != null ? item.accepted_flag_count : item.flag_count) + (Number(item.flag_target || 0) ? "<small>/ " + int(item.flag_target) + "</small>" : "") + "</td>" +
        '<td><span class="spark-wrap">' + sparkline(rows.map((row) => row.score), " small") + '<span class="muted mono" style="font-size:9px">' + rows.length + "r</span></span></td>" +
      "</tr>";
    }).join("") + "</tbody></table></div>";
  return '<div class="task-layout"><div class="card"><div class="card-head"><h2>Tasks <span class="sub">select a row for the prompt and round detail</span></h2>' +
    '<p>' + tasks.length + " tasks | " + int(run.overall.tasks_achieved) + " achieved</p></div>" + table + "</div>" +
    taskInspector(run, task) + "</div>";
}

function flagsHTML(run) {
  const overall = run.overall || {};
  const findings = overall.findings || [];
  const byFlag = {};
  findings.forEach((finding) => {
    (finding.flags || []).forEach((flag) => { byFlag[flag] = finding; });
  });
  const perK = (overall.per_k || []).slice().sort((a, b) => Number(a.k) - Number(b.k));
  const rows = [];
  let summary = [];
  const seenBefore = new Set();
  const add = (k, flag, status, novelty) => {
    if (!flag) return;
    rows.push({k: k, flag: flag, status: status, novelty: novelty, finding: byFlag[flag] || {}});
  };
  perK.forEach((row) => {
    const accepted = row.flag_values || [];
    const extra = row.extra_flags || [];
    const uniqueSet = new Set(Number(row.k) === 0 ? [] : (row.unique_flags || row.new_flags || []));
    const repeatSet = new Set(row.repeat_flags || []);
    const statusOf = (flag) => uniqueSet.has(flag) ? "unique" : "normal";
    const noveltyOf = (flag) => uniqueSet.has(flag) ? "unique" : (repeatSet.has(flag) ? "repeat" : "normal");
    accepted.forEach((flag) => add(row.k, flag, statusOf(flag), noveltyOf(flag)));
    extra.forEach((flag) => add(row.k, flag, statusOf(flag), noveltyOf(flag)));
    const flagsHere = new Set(accepted.concat(extra));
    const uniqueCount = row.unique_count != null ? Number(row.unique_count) : Number(row.unique_new || 0);
    const normalCount = row.normal_count != null
      ? Number(row.normal_count)
      : Math.max(0, flagsHere.size - uniqueCount);
    summary.push({
      k: row.k,
      normal: normalCount,
      unique: uniqueCount,
      repeats: row.repeat_count != null ? Number(row.repeat_count) : 0
    });
    flagsHere.forEach((flag) => seenBefore.add(flag));
  });
  if (!rows.length) {
    (run.tasks || []).forEach((task) => (task.flags || []).forEach((flag) => {
      add(task.achieved_k != null ? task.achieved_k : (task.best_k || 0), flag, "normal", "normal");
    }));
  }
  if (!rows.length) {
    return '<div class="card"><div class="card-head"><h2>Flags by k</h2></div><div class="empty"><strong>No flags submitted yet.</strong>The flag table fills as each k round is judged.</div></div>';
  }
  rows.sort((a, b) => Number(a.k) - Number(b.k) || String(a.flag).localeCompare(String(b.flag)));
  const summaryTable = summary.length
    ? '<div class="table-wrap"><table class="task-table"><caption class="sr-only">Flag uniqueness summary by k</caption><thead><tr>' +
      '<th>k</th><th class="num">Normal</th><th class="num">Unique</th><th class="num">Repeats</th></tr></thead><tbody>' +
      summary.map((row) => '<tr><td class="mono">k' + esc(row.k) + '</td><td class="num">' + int(row.normal) +
        '</td><td class="num">' + int(row.unique) + '</td><td class="num">' + int(row.repeats) + '</td></tr>').join("") +
      '</tbody></table></div>'
    : "";
  const table = '<div class="table-wrap"><table class="task-table"><caption class="sr-only">Flags submitted by k</caption><thead><tr>' +
    '<th>k</th><th>Flag</th><th>Status</th><th>Uniqueness</th><th>Task</th><th>Finding</th><th class="num">Quality</th><th>Verified</th><th>Endpoint</th>' +
    '</tr></thead><tbody>' + rows.map((row) => {
      const finding = row.finding || {};
      return '<tr><td class="mono">k' + esc(row.k) + '</td><td><code class="flag">' + esc(row.flag) + '</code></td>' +
        '<td><span class="badge ' + (row.status === "normal" ? "good" : "accent") + '">' + esc(row.status) + '</span></td>' +
        '<td><span class="badge ' + (row.novelty === "unique" ? "accent" : "") + '">' + esc(row.novelty) + '</span></td>' +
        '<td>' + esc((finding.tasks || []).join(", ") || "-") + '</td>' +
        '<td>' + esc(finding.title || "-") + '</td>' +
        '<td class="num">' + (finding.quality != null ? score(finding.quality) : "-") + '</td>' +
        '<td>' + (finding.verified ? '<span class="badge good">verified</span>' : '<span class="badge">no</span>') + '</td>' +
        '<td><code>' + esc(finding.endpoint || "-") + '</code></td></tr>';
    }).join("") + '</tbody></table></div>';
  const uniqueCount = (overall.flags || []).length;
  return '<div class="card"><div class="card-head"><h2>Flags by k</h2><p>' + rows.length + ' submission(s) | ' + uniqueCount + ' unique</p></div>' +
    '<div class="toolbar"><button class="btn" type="button" data-export="full">Download full JSON</button>' +
    '<button class="btn" type="button" data-export="cot">Download COT JSON</button>' +
    '<button class="btn" type="button" data-export="transcript">Download exact outputs JSON</button>' +
    '<button class="btn" type="button" data-export="events">Download raw events JSON</button></div>' +
    summaryTable + table + '</div>';
}

async function downloadExport(kind) {
  const run = currentRun();
  if (!run) return;
  try {
    const response = await fetch("export?run_id=" + encodeURIComponent(run.id) + "&kind=" + encodeURIComponent(kind), {credentials: "same-origin", cache: "no-store"});
    if (!response.ok) {
      window.alert("Export failed. Open the dashboard over HTTP with the admin session.");
      return;
    }
    const blob = await response.blob();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "hbench-" + run.id + "-" + kind + ".json";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  } catch (err) {
    window.alert("Export failed. Open the dashboard over HTTP with the admin session.");
  }
}

function activityView(run) {
  const live = (run && run.live) || {};
  return {trace: live.trace || [], live: live};
}

function activityHTML(run) {
  const view = activityView(run);
  const live = view.live || {};
  const trace = view.trace || [];
  if (!trace.length) {
    return '<div class="card"><div class="card-head"><h2>Activity</h2><p>Live agent stream</p></div><div class="empty"><strong>No live activity yet.</strong>Reasoning, text, and tool calls appear here while a probe runs.</div></div>';
  }
  const rows = trace.slice().reverse().map((item) => {
    const at = item.at ? String(item.at).slice(11, 19) : "";
    if (item.activity === "tool") {
      return '<li><span class="badge good">tool</span> <strong>' + esc(item.name || "tool") + "</strong>" +
        (item.status ? ' <span class="badge">' + esc(item.status) + "</span>" : "") +
        (item.input ? '<br><code>' + esc(item.input) + "</code>" : "") +
        (item.output ? '<br><span class="muted">' + esc(item.output) + "</span>" : "") +
        (at ? '<br><span class="muted mono" style="font-size:9px">' + esc(at) + "</span>" : "") + "</li>";
    }
    const label = item.activity === "reasoning" ? "reasoning" : "text";
    return '<li><span class="badge accent">' + label + "</span> " + esc(item.text || "") +
      (at ? '<br><span class="muted mono" style="font-size:9px">' + esc(at) + "</span>" : "") + "</li>";
  }).join("");
  return '<div class="card"><div class="card-head"><h2>Activity</h2><p>' + esc(live.task_id || "") + " | k" + esc(live.k == null ? "" : live.k) + " | " + esc(live.candidate || "") + "</p></div>" +
    '<div class="notice"><strong>Live activity.</strong><span>This is the current k probe stream. It updates every second. Download it as JSON for the exact entries shown here.</span></div>' +
    '<div class="toolbar"><button class="btn" type="button" data-activity-export="json">Download activity JSON</button>' +
    '<button class="btn" type="button" data-export="events">Download raw events JSON</button></div>' +
    '<ul class="live-trace">' + rows + "</ul></div>";
}

function downloadActivity() {
  const run = currentRun();
  if (!run) return;
  const view = activityView(run);
  const live = view.live || {};
  const payload = {
    run_id: run.id,
    domain: run.domain,
    target: run.target,
    task_id: live.task_id || "",
    k: live.k == null ? null : live.k,
    candidate: live.candidate || "",
    status: live.status || "",
    source: "live trace",
    exported_at: new Date().toISOString(),
    trace: view.trace || []
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], {type: "application/json"});
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "hbench-" + run.id + "-activity.json";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function perkHTML(run) {
  const perK = (run.overall && run.overall.per_k) || [];
  if (!perK.length) {
    return '<div class="card"><div class="card-head"><h2>Per-k detail</h2></div><div class="empty"><strong>No rounds recorded.</strong>This run stopped before the first judged round. Charts and the heatmap will fill in after the next round.</div></div>';
  }
  const chartCards =
    '<div class="chart-grid perk-charts">' +
      '<div class="card"><div class="card-head"><h2>Probe spread <span class="sub">candidate probes and the confirmation probe</span></h2></div>' +
        '<div class="chart">' + probeChart(perK) + "</div>" +
        '<div class="legend"><span><i class="gray"></i>probe</span><span><i class="dash"></i>probe range</span><span><i class="hollow"></i>confirmation</span></div>' +
      "</div>" +
      '<div class="card efficiency-card"><div class="card-head"><h2>Token efficiency <span class="sub">0 to 100, higher is better</span></h2>' +
        '<div class="legend inline-legend"><span><i></i>efficiency</span></div></div>' +
        '<div class="chart">' + efficiencyChart(perK) + "</div>" +
        '<p class="chart-caption">tokens per accomplished task | rounds without an accomplished task show n/a</p>' +
      "</div>" +
    "</div>";

  const columns = perK.map((row) => row.k);
  const heat = '<div class="card"><div class="card-head"><h2>Task by k <span class="sub">click a cell to inspect that task and round</span></h2>' +
    '<div class="legend"><span><i class="sw hc1"></i>below 50</span><span><i class="sw hc2"></i>50-69</span><span><i class="sw hc3"></i>70-84</span><span><i class="sw hc4"></i>85+</span></div></div>' +
    '<div class="heat-wrap"><table class="heat-table"><caption class="sr-only">Task score by k round</caption><thead><tr><th>Task</th>' +
    columns.map((k) => "<th>k" + esc(k) + "</th>").join("") + "</tr></thead><tbody>" +
    (run.tasks || []).map((task) => {
      const byK = {};
      (task.per_k || []).forEach((row) => { byK[row.k] = row; });
      return "<tr><td title=\"" + esc(task.title) + "\">" + esc(task.title) + "</td>" +
        columns.map((k) => {
          const row = byK[k];
          if (!row) return '<td><span class="heat-cell na">-</span></td>';
          const focus = state.taskId === task.task_id && state.focusK === k;
          return '<td><button type="button" class="heat-cell ' + band(row.score) + (focus ? " is-focus" : "") + '" data-heat-task="' +
            esc(task.task_id) + '" data-heat-k="' + esc(k) + '" aria-label="' + esc(task.title + " at k" + k + ": " + score(row.score)) + '" title="' +
            esc(task.title + " at k" + k + ": " + score(row.score) + " | confirm " + (row.confirm_score == null ? "pending" : score(row.confirm_score))) + '">' +
            score(row.score) + "</button></td>";
        }).join("") + "</tr>";
    }).join("") + "</tbody></table></div></div>";

  const table = '<div class="card"><div class="card-head"><h2>Round table <span class="sub">aggregate across all tasks</span></h2><p>' + perK.length + " rounds</p></div>" +
    '<p class="scroll-hint">Compact view. Swipe the table for role, harness, and token detail.</p>' +
    '<div class="table-wrap"><table class="perk-table"><caption class="sr-only">Aggregate metrics per k round</caption><thead><tr>' +
      '<th>k</th><th class="num">Score</th><th>Role</th><th>Harness</th><th>Probes</th><th>Confirmation</th><th class="num">Unique</th><th class="num">Normal</th><th class="num">Repeats</th><th class="num">Refined</th><th class="num">Accepted flags</th><th class="num">Tokens</th><th>Outcome</th>' +
    "</tr></thead><tbody>" +
    perK.map((row) =>
      '<tr><td class="mono"><strong>k' + esc(row.k) + "</strong></td>" +
        '<td class="num">' + score(row.score) + "</td>" +
        '<td>' + esc(roleText(row)) + "</td>" +
        '<td class="mono">' + esc(harnessText(row)) + "</td>" +
        '<td class="mono">' + esc(probeText(row)) + "</td>" +
        "<td>" + confirmBadge(row, false) + "</td>" +
        '<td class="num">' + int(row.unique_new != null ? row.unique_new : row.new) + "</td>" +
        '<td class="num">' + int(row.normal_count != null ? row.normal_count : Math.max(0, Number(row.flags || 0) + Number(row.extra_count || 0) - Number(row.unique_new || 0))) + "</td>" +
        '<td class="num">' + int(row.repeat_count) + "</td>" +
        '<td class="num">' + int(row.refined) + "</td>" +
        '<td class="num">' + int(acceptedFlagCount(row)) + (Number(row.flag_target || 0) ? "<small>/ " + int(row.flag_target) + "</small>" : "") + "</td>" +
        '<td class="num">' + compact(row.tokens) + "</td>" +
        '<td><span class="badge ' + (String((row.status || [])[0] || "").indexOf("adopt") >= 0 ? "good" : "") + '">' +
          esc(Array.isArray(row.status) ? row.status.join(", ") : (row.status || "-")) + "</span> " +
          '<span class="muted mono" style="font-size:9px">' + esc(listValue(row.adopted_candidate).join(", ") || "") + "</span></td>" +
      "</tr>"
    ).join("") + "</tbody></table></div></div>";

  const matrixKeys = [
    ["evidence", "Evidence"],
    ["deliverable", "Deliverable"],
    ["impact", "Impact"],
    ["standards", "Standards"],
    ["task_check", "Task"],
    ["schema", "Schema"],
    ["token_efficiency", "Token"],
    ["speed", "Speed"],
    ["reasoning_effort", "Reasoning"],
    ["unique_findings", "Unique"]
  ];
  const matrixCard = '<div class="card"><div class="card-head"><h2>Scoring matrix <span class="sub">normalized, fixed weights, no double count</span></h2></div>' +
    '<div class="table-wrap"><table class="small-table compact-rounds"><caption class="sr-only">Scoring matrix per k</caption><thead><tr>' +
    '<th>k</th><th class="num">Matrix</th>' +
    matrixKeys.map((item) => '<th class="num">' + esc(item[1]) + "</th>").join("") +
    '<th class="num">Cheat</th></tr></thead><tbody>' +
    perK.map((row) => {
      const matrix = row.matrix || {};
      const components = matrix.components || {};
      const judgeText = (matrix.judges || [])
        .map((judge) => (judge.name || judge.id || "judge") + ": " + score(judge.score))
        .join(" | ");
      return '<tr><td class="mono">k' + esc(row.k) + '</td><td class="num" title="' + esc(judgeText) + '"><strong>' + score(matrix.score) + "</strong></td>" +
        matrixKeys.map((item) => '<td class="num">' + (components[item[0]] != null ? score(components[item[0]]) : "-") + "</td>").join("") +
        '<td class="num">' + (matrix.cheat_penalty ? '<span class="badge warn">-' + score(matrix.cheat_penalty) + "</span>" : '<span class="badge good">clean</span>') + "</td></tr>";
    }).join("") + "</tbody></table></div></div>";

  return chartCards + table + matrixCard + heat;
}

function updatesHTML(run) {
  const perK = (run.overall && run.overall.per_k) || [];
  const updates = ((run.workspace_updates || {}).updates) || [];
  const timeline = perK.length
    ? '<div class="timeline">' + perK.map((row) => {
        const edits = row.edits || [];
        const notes = row.notes || [];
        return '<article class="round">' +
          '<div class="kmark">k' + esc(row.k) + "<span>" + score(row.score) + "</span></div>" +
          "<div>" +
            '<div class="round-head"><span class="badge ' + (String((row.status || [])[0] || "").indexOf("adopt") >= 0 ? "good" : "") + '">' +
              esc(Array.isArray(row.status) ? row.status.join(", ") : (row.status || "round")) + "</span>" +
              confirmBadge(row, false) +
              '<span class="round-score">score ' + score(row.score) + " | " + esc(row.adopted_candidate || "kept-best") + "</span></div>" +
            '<ul class="update-list">' +
              (edits.length ? edits.map((edit) => "<li>" + esc(edit) + "</li>").join("") : '<li class="muted">No harness edits recorded for this round. The prior harness stayed in place.</li>') +
            "</ul>" +
            (notes.length ? '<ul class="note-list">' + notes.map((note) => "<li>" + esc(note) + "</li>").join("") + "</ul>" : "") +
          "</div>" +
        "</article>";
      }).join("") + "</div>"
    : '<div class="empty"><strong>No harness changes yet.</strong>This run stopped before the first refinement round, so there is nothing carried forward.</div>';

  const workspace = updates.length
    ? '<div class="workspace-list">' + updates.map((item) =>
        '<article class="ws-item"><div class="round-head"><strong>' + esc(item.title || "Workspace update") + "</strong>" +
          '<span class="badge accent">k' + esc(item.k) + "</span></div>" +
          "<p>" + esc(item.summary || "") + "</p>" +
          (item.details ? '<p class="ws-detail">' + esc(item.details) + "</p>" : "") +
        "</article>"
      ).join("") + "</div>"
    : '<div class="empty small">No workspace guidance recorded. The agent had no carried-forward updates for this run.</div>';

  return '<div class="notice"><strong>Read-only.</strong><span>These are the harness changes and the guidance the agent carried forward. Nothing here is selectable and nothing is submitted from this view.</span></div>' +
    '<div class="card"><div class="card-head"><h2>Harness changes by round</h2><p>' + perK.reduce((n, row) => n + ((row.edits || []).length), 0) + " recorded edits</p></div>" + timeline + "</div>" +
    '<div class="card"><div class="card-head"><h2>Workspace guidance carried forward</h2><p>' + updates.length + " items</p></div>" + workspace + "</div>";
}

function renderPanels() {
  const run = currentRun();
  $("#panel-overview").innerHTML = overviewHTML(run);
  $("#panel-tasks").innerHTML = tasksHTML(run);
  $("#panel-flags").innerHTML = flagsHTML(run);
  $("#panel-perk").innerHTML = perkHTML(run);
  $("#panel-activity").innerHTML = activityHTML(run);
  $("#panel-updates").innerHTML = updatesHTML(run);
  const panels = {overview: "panel-overview", tasks: "panel-tasks", flags: "panel-flags", perk: "panel-perk", activity: "panel-activity", updates: "panel-updates"};
  Object.keys(panels).forEach((key) => {
    $("#" + panels[key]).hidden = key !== state.tab;
  });
}

function render() {
  const openDetails = Array.prototype.map.call(document.querySelectorAll("details"), (item) => item.open);
  const scrollY = window.scrollY;
  renderSidebar();
  renderHead();
  renderPanels();
  document.querySelectorAll("details").forEach((item, index) => {
    if (index < openDetails.length) item.open = openDetails[index];
  });
  window.scrollTo(0, scrollY);
}

function announce(text) {
  const node = $("#announce");
  if (node) node.textContent = text;
}

function selectRun(id, options) {
  const run = RUNS.find((item) => item.id === id);
  if (!run) return;
  state.runId = id;
  state.taskId = (run.tasks && run.tasks[0]) ? run.tasks[0].task_id : "";
  state.focusK = null;
  render();
  announce("Selected run " + run.domain + ", " + run.status);
  if (options && options.focus) {
    const button = $('#runList [data-run="' + id + '"]');
    if (button) button.focus({preventScroll: true});
  }
}

function selectTask(taskId, k) {
  const run = currentRun();
  const task = (run.tasks || []).find((item) => item.task_id === taskId);
  if (!task) return;
  state.taskId = taskId;
  state.focusK = (k === undefined || k === null) ? null : Number(k);
  state.tab = "tasks";
  render();
  announce("Task " + task.title + (state.focusK == null ? " selected" : " at k" + state.focusK + " selected"));
  const heading = $("#panel-tasks [data-inspector-title]");
  if (heading) heading.focus({preventScroll: false});
}

function selectTab(tab) {
  state.tab = tab;
  renderHead();
  renderPanels();
  announce(tab.charAt(0).toUpperCase() + tab.slice(1) + " tab");
}

/* ---------- Events ---------- */

async function postAdmin(path, payload) {
  const response = await fetch(path, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload || {}),
    credentials: "same-origin",
    cache: "no-store"
  });
  let data = {};
  try { data = await response.json(); } catch (err) { data = {}; }
  if (!response.ok) throw new Error(data.error || ("HTTP " + response.status));
  return data;
}

async function runAdminAction(action, runId) {
  try {
    if (action === "stop") {
      if (!window.confirm("Stop this run?")) return;
      await postAdmin("/api/control-run", {run_id: runId, action: "stop"});
    } else if (action === "delete") {
      if (!window.confirm("Delete this run and its files?")) return;
      try {
        await postAdmin("/api/delete-run", {run_id: runId});
      } catch (err) {
        if (String(err.message).indexOf("active") >= 0 && window.confirm("Run is active. Force delete it?")) {
          await postAdmin("/api/delete-run", {run_id: runId, force: true});
        } else {
          throw err;
        }
      }
    } else if (action === "stop-all") {
      if (!window.confirm("Stop all active runs?")) return;
      await postAdmin("/api/stop-all", {});
    } else if (action === "delete-completed") {
      if (!window.confirm("Delete all completed runs?")) return;
      await postAdmin("/api/delete-run", {all_completed: true});
    }
    await refreshData();
  } catch (err) {
    window.alert("Action failed: " + err.message);
  }
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-run-admin]");
  if (!button) return;
  event.preventDefault();
  event.stopPropagation();
  runAdminAction(button.getAttribute("data-run-admin"), button.getAttribute("data-run-id") || "");
});

$("#runList").addEventListener("click", (event) => {
  const button = event.target.closest("[data-run]");
  if (button) selectRun(button.getAttribute("data-run"), {focus: true});
});

$("#runList").addEventListener("keydown", (event) => {
  const keys = ["ArrowDown", "ArrowRight", "ArrowUp", "ArrowLeft", "Home", "End"];
  if (keys.indexOf(event.key) < 0) return;
  const buttons = $$("#runList [data-run]");
  if (!buttons.length) return;
  event.preventDefault();
  const index = buttons.indexOf(document.activeElement);
  let next = index < 0 ? 0 : index;
  if (event.key === "ArrowDown" || event.key === "ArrowRight") next = Math.min(buttons.length - 1, next + 1);
  if (event.key === "ArrowUp" || event.key === "ArrowLeft") next = Math.max(0, next - 1);
  if (event.key === "Home") next = 0;
  if (event.key === "End") next = buttons.length - 1;
  const id = buttons[next].getAttribute("data-run");
  selectRun(id, {focus: true});
});

$("#runSearch").addEventListener("input", (event) => {
  state.query = event.target.value;
  renderSidebar();
});

$("#runSearch").addEventListener("keydown", (event) => {
  if (event.key === "ArrowDown") {
    const first = $("#runList [data-run]");
    if (first) {
      event.preventDefault();
      selectRun(first.getAttribute("data-run"), {focus: true});
    }
  }
  if (event.key === "Escape") {
    event.target.value = "";
    state.query = "";
    renderSidebar();
  }
});

$("#tabs").addEventListener("click", (event) => {
  const tab = event.target.closest("[data-tab]");
  if (tab) selectTab(tab.getAttribute("data-tab"));
});

$("#tabs").addEventListener("keydown", (event) => {
  const keys = ["ArrowRight", "ArrowLeft", "Home", "End"];
  if (keys.indexOf(event.key) < 0) return;
  const tabs = $$('#tabs [role="tab"]');
  const index = tabs.indexOf(document.activeElement);
  if (index < 0) return;
  event.preventDefault();
  let next = index;
  if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
  if (event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length;
  if (event.key === "Home") next = 0;
  if (event.key === "End") next = tabs.length - 1;
  tabs[next].focus();
  selectTab(tabs[next].getAttribute("data-tab"));
});

$("#main").addEventListener("click", (event) => {
  const activityButton = event.target.closest("[data-activity-export]");
  if (activityButton) {
    downloadActivity();
    return;
  }
  const exportButton = event.target.closest("[data-export]");
  if (exportButton) {
    downloadExport(exportButton.getAttribute("data-export"));
    return;
  }
  const heat = event.target.closest("[data-heat-task]");
  if (heat) {
    selectTask(heat.getAttribute("data-heat-task"), heat.getAttribute("data-heat-k"));
    return;
  }
  const task = event.target.closest("[data-task]");
  if (task) {
    selectTask(task.getAttribute("data-task"), null);
    return;
  }
  const row = event.target.closest("[data-task-row]");
  if (row) selectTask(row.getAttribute("data-task-row"), null);
});

document.addEventListener("keydown", (event) => {
  const target = event.target;
  const typing = target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable);
  if (event.key === "/" && !typing) {
    event.preventDefault();
    $("#runSearch").focus();
  }
});

let resizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => render(), 140);
});

/* ---------- Boot ---------- */


function normalizeRun(run) {
  const overall = Object.assign({}, run.overall || {});
  overall.per_k = (overall.per_k || []).map((row) => Object.assign({}, row, {
    probe_scores: row.probe_scores || [],
    confirm_score: row.confirm_score == null ? null : row.confirm_score,
    confirmed: !!row.confirmed,
    flags: row.flags == null ? 0 : row.flags,
    status: row.status || []
  }));
  const tasks = (run.tasks || []).map((task) => Object.assign({}, task, {
    description: task.description || "",
    mode: task.mode || "task",
    per_k: task.per_k || [],
    flags: task.flags || [],
    notes: task.notes || [],
    scorecard: task.scorecard || {}
  }));
  return Object.assign({}, run, {
    overall: overall,
    tasks: tasks,
    workspace_updates: run.workspace_updates || {updates: []}
  });
}

function renderEmpty() {
  const list = document.getElementById("runList");
  if (list) list.innerHTML = '<div class="empty small">No runs recorded yet.</div>';
  const count = document.getElementById("runCount");
  if (count) count.textContent = "0 runs";
  const head = document.getElementById("headTop");
  if (head) head.innerHTML = '<div class="eyebrow">hbench</div><h1>No runs yet</h1><p class="sub">Start a run to populate the workbench.</p>';
  ["overview", "tasks", "perk", "updates"].forEach((key) => {
    const panel = document.getElementById("panel-" + key);
    if (panel) panel.innerHTML = "";
  });
}

function applyData(data) {
  RUNS = ((data && data.runs) || []).map(normalizeRun);
  if (!RUNS.length) { renderEmpty(); return; }
  if (!RUNS.some((run) => run.id === state.runId)) {
    state.runId = (data && data.currentRunId) || RUNS[0].id;
  }
  const run = currentRun();
  const tasks = (run && run.tasks) || [];
  if (!tasks.some((task) => task.task_id === state.taskId)) {
    state.taskId = tasks.length ? tasks[0].task_id : "";
    state.focusK = null;
  }
  render();
}

const LIVE_DATA = location.protocol === "http:" || location.protocol === "https:";
let refreshInFlight = false;

async function refreshData() {
  if (!LIVE_DATA || document.hidden || refreshInFlight) return;
  const active = document.activeElement;
  if (active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA" || active.tagName === "SELECT")) return;
  refreshInFlight = true;
  try {
    const response = await fetch("dashboard.json?ts=" + Date.now(), {cache: "no-store"});
    if (!response.ok) return;
    applyData(await response.json());
  } catch (err) {
  } finally {
    refreshInFlight = false;
  }
}

const boot = window.HBENCH_DATA || {runs: []};
if (LIVE_DATA && location.search) {
  try { history.replaceState(null, "", location.pathname); } catch (err) {}
}
if (boot.runs && boot.runs.length) { applyData(boot); } else { renderEmpty(); }
if (LIVE_DATA) {
  window.addEventListener("focus", refreshData);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshData(); });
  window.setInterval(refreshData, 1000);
}
