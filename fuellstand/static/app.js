/* Füllstand-Agent – gemeinsame Hilfsfunktionen (ohne Build-Schritt, ohne externe Bibliotheken) */
"use strict";

const FA = {
  labelClass(label) {
    return label ? "l-" + label.replace(/\s+/g, "-") : "";
  },
  badge(label) {
    return `<span class="badge ${FA.labelClass(label)}">${FA.esc(label || "unbekannt")}</span>`;
  },
  esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  },
  fmtTime(iso) {
    if (!iso) return "–";
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleString("de-DE", { dateStyle: "short", timeStyle: "medium" });
  },
  pct(v) {
    return v == null ? "–" : Math.round(v * 100) + " %";
  },
  async api(url, opts = {}) {
    const o = { headers: {}, ...opts };
    if (o.json !== undefined) {
      o.body = JSON.stringify(o.json);
      o.headers["Content-Type"] = "application/json";
      o.method = o.method || "POST";
      delete o.json;
    }
    let res;
    try {
      res = await fetch(url, o);
    } catch (e) {
      throw new Error("Server nicht erreichbar");
    }
    const ct = res.headers.get("Content-Type") || "";
    const data = ct.includes("json") ? await res.json() : await res.text();
    if (!res.ok || (data && data.ok === false)) {
      const msg = (data && (data.error || (data.errors && data.errors.join("\n")) || data.info)) || `HTTP ${res.status}`;
      const err = new Error(msg);
      err.data = data;
      throw err;
    }
    return data;
  },
  toast(msg, type = "") {
    const t = document.getElementById("toast");
    t.textContent = msg;
    t.className = "toast " + type;
    t.hidden = false;
    clearTimeout(FA._tt);
    FA._tt = setTimeout(() => (t.hidden = true), type === "err" ? 7000 : 3500);
  },
  async withBusy(btn, fn) {
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = "⏳ " + old;
    try {
      return await fn();
    } catch (e) {
      FA.toast(e.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  },
  lightbox(src) {
    const el = document.createElement("div");
    el.className = "lightbox";
    el.innerHTML = `<img src="${src}" alt="Bild">`;
    el.onclick = () => el.remove();
    document.body.appendChild(el);
  },

  /** Verlaufsdiagramm: Stufen-Linie für das Label + Konfidenz-Linie. */
  drawHistory(canvas, rows) {
    const wrap = canvas.parentElement;
    const dpr = window.devicePixelRatio || 1;
    const W = wrap.clientWidth, H = wrap.clientHeight;
    canvas.width = W * dpr; canvas.height = H * dpr;
    canvas.style.width = W + "px"; canvas.style.height = H + "px";
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    const css = getComputedStyle(document.documentElement);
    const col = n => css.getPropertyValue(n).trim();
    ctx.clearRect(0, 0, W, H);
    ctx.font = "12px system-ui, sans-serif";
    const padL = 70, padR = 12, padT = 10, padB = 26;
    const levels = { "voll": 2, "fast leer": 1, "leer": 0 };
    const y = v => padT + (H - padT - padB) * (1 - v / 2);
    ctx.strokeStyle = col("--border"); ctx.fillStyle = col("--muted");
    [["voll", 2], ["fast leer", 1], ["leer", 0]].forEach(([n, v]) => {
      ctx.beginPath(); ctx.moveTo(padL, y(v)); ctx.lineTo(W - padR, y(v)); ctx.stroke();
      ctx.fillText(n, 6, y(v) + 4);
    });
    if (!rows.length) {
      ctx.fillText("Noch keine Messwerte im Zeitraum", padL + 10, H / 2);
      return;
    }
    const t = rows.map(r => new Date(r.ts).getTime());
    const t0 = Math.min(...t), t1 = Math.max(...t, t0 + 60000);
    const x = ts => padL + (W - padL - padR) * (ts - t0) / (t1 - t0);
    // Zeitachse
    for (let i = 0; i <= 4; i++) {
      const ts = t0 + (t1 - t0) * i / 4;
      const label = new Date(ts).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
      const tx = Math.min(Math.max(x(ts) - 35, padL - 20), W - 80);
      ctx.fillText(label, tx, H - 6);
    }
    // Konfidenz (dünn, grau, 0..1 -> leer..voll Achse)
    ctx.strokeStyle = col("--muted"); ctx.globalAlpha = .5; ctx.lineWidth = 1;
    ctx.beginPath();
    rows.forEach((r, i) => { const px = x(t[i]), py = y(r.confidence * 2); i ? ctx.lineTo(px, py) : ctx.moveTo(px, py); });
    ctx.stroke(); ctx.globalAlpha = 1;
    // Stabiles Label als Stufenlinie, farbig je Segment
    ctx.lineWidth = 3;
    const colors = { "voll": col("--voll"), "fast leer": col("--fast"), "leer": col("--leer") };
    for (let i = 0; i < rows.length; i++) {
      const v = levels[rows[i].label] ?? 0;
      const xa = x(t[i]), xb = i + 1 < rows.length ? x(t[i + 1]) : W - padR;
      ctx.strokeStyle = colors[rows[i].label] || col("--unk");
      ctx.beginPath(); ctx.moveTo(xa, y(v)); ctx.lineTo(xb, y(v)); ctx.stroke();
      if (i + 1 < rows.length && rows[i + 1].label !== rows[i].label) {
        ctx.strokeStyle = col("--border"); ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(xb, y(v)); ctx.lineTo(xb, y(levels[rows[i + 1].label] ?? 0)); ctx.stroke();
        ctx.lineWidth = 3;
      }
      // Rohwerte als Punkte
      ctx.fillStyle = colors[rows[i].raw_label] || col("--unk");
      ctx.beginPath(); ctx.arc(xa, y(levels[rows[i].raw_label] ?? 0), 2.2, 0, 7); ctx.fill();
    }
  },
};
