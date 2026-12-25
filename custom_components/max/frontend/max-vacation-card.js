/*
 * max-vacation-card — avvia, mostra e annulla la modalità vacanza dei dispositivi MAX!.
 *
 * Configurazione: non serve indicare nessuna entità, la card trova da sola il Cube
 * e i termostati dell'integrazione MAX! e li propone in una tendina.
 *
 *   type: custom:max-vacation-card
 *   one_per_room: true            # opzionale (default true): "Tutta la casa" più una voce
 *                                 # per stanza, cioè il termostato a muro (o, se manca, il
 *                                 # primo termostato del radiatore).
 *                                 # false = elenca tutti i termostati, raggruppati per stanza.
 *   default_temp: 16              # opzionale
 *   default_days: 7               # opzionale (fine proposta: oggi + N giorni alle 18:00)
 *
 * Un termostato vale per tutta la sua stanza (il MAX! applica la vacanza alla stanza).
 * Usa l'azione max.set_vacation; per annullare rimette il climate in "auto".
 */

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pad = (n) => String(n).padStart(2, "0");

class MaxVacationCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._busy = false;
    this._msg = null;
    this._entity = null;
    this.shadowRoot.addEventListener("click", (e) => this._onClick(e));
    this.shadowRoot.addEventListener("change", (e) => this._onChange(e));
    this.shadowRoot.addEventListener("focusout", () => {
      setTimeout(() => {
        if (this._pending && !this._focused()) { this._pending = false; this._form = this._safeRead(); this._render(); }
      }, 0);
    });
  }

  static getStubConfig() { return {}; }

  setConfig(config) {
    this._config = { one_per_room: true, default_temp: 16, default_days: 7, ...config };
    this._entity = null;
    this._form = null;
    this._render();
  }

  set hass(hass) {
    const old = this._hass && this._entity && this._hass.states[this._entity];
    const first = !this._hass;
    this._hass = hass;
    if (!this._entity) this._entity = this._cubeEntity();
    const cur = this._entity && hass.states[this._entity];
    // Home Assistant chiama questo setter a ogni cambio di QUALSIASI entità:
    // ridisegna solo se cambia lo stato di quella scelta, e mai mentre
    // l'utente sta usando la tendina o i campi (il ridisegno li chiuderebbe).
    if (!first && old === cur) return;
    if (!first && this._focused()) { this._pending = true; return; }
    this._render();
  }

  _focused() {
    const a = this.shadowRoot && this.shadowRoot.activeElement;
    return !!a && ["SELECT", "INPUT"].includes(a.tagName);
  }

  getCardSize() { return 3; }

  /* ------------------------------ entità ------------------------------ */

  _ent(e) { return (this._hass.entities && this._hass.entities[e]) || {}; }
  _dev(e) { return (this._hass.devices && this._hass.devices[this._ent(e).device_id]) || {}; }
  _isMax(e) { return this._ent(e).platform === "max"; }

  _cubeEntity() {
    const ids = Object.keys((this._hass && this._hass.states) || {}).filter((e) => e.startsWith("climate.") && this._isMax(e));
    return ids.find((e) => this._dev(e).model === "MAX! Cube") || ids[0] || null;
  }

  _choices() {
    const h = this._hass;
    const area = (e) => {
      const id = this._ent(e).area_id || this._dev(e).area_id;
      return (id && h.areas && h.areas[id] && h.areas[id].name) || "";
    };
    const label = (e) => (h.states[e] && h.states[e].attributes.friendly_name) || e;
    let list = Object.keys(h.states).filter((e) => e.startsWith("climate.") && this._isMax(e)).map((e) => ({
      id: e, cube: this._dev(e).model === "MAX! Cube", model: this._dev(e).model || "", group: area(e), label: label(e),
    }));
    list.sort((a, b) => (b.cube - a.cube) || a.group.localeCompare(b.group) || a.label.localeCompare(b.label));
    if (this._config.one_per_room === false) return list;
    const rank = (x) => (x.model === "MAX! Wall Thermostat" ? 0 : 1);
    const out = [];
    for (const x of list) {
      if (x.cube || !x.group) { out.push(x); continue; }   // Cube e termostati senza area restano voci singole
      const i = out.findIndex((y) => !y.cube && y.group === x.group);
      if (i < 0) out.push(x);
      else if (rank(x) < rank(out[i])) out[i] = x;
    }
    return out.map((x) => (!x.cube && x.group ? { ...x, label: x.group, group: "" } : x));
  }

  _selectorHtml(dis) {
    const list = this._choices();
    if (list.length < 2) return "";
    const opt = (x) => `<option value="${esc(x.id)}" ${x.id === this._entity ? "selected" : ""}>${esc(x.cube ? "Tutta la casa" : x.label)}</option>`;
    let html = list.filter((x) => x.cube).map(opt).join("");
    const groups = [];
    for (const x of list.filter((y) => !y.cube)) {
      const g = groups.find((y) => y.name === x.group);
      if (g) g.items.push(x); else groups.push({ name: x.group, items: [x] });
    }
    html += groups.map((g) => g.name
      ? `<optgroup label="${esc(g.name)}">${g.items.map(opt).join("")}</optgroup>`
      : g.items.map(opt).join("")).join("");
    return `<select class="pick" data-act="pick" ${dis} aria-label="${this._config.one_per_room === false ? "Termostato" : "Stanza"}">${html}</select>`;
  }

  _scopeText(st) {
    if (!st) return "";
    if (this._dev(this._entity).model === "MAX! Cube") return "Vale per tutte le stanze.";
    const id = this._ent(this._entity).area_id || this._dev(this._entity).area_id;
    const area = id && this._hass.areas && this._hass.areas[id] && this._hass.areas[id].name;
    return area ? `Vale per tutta la stanza ${esc(area)}.` : "Vale per tutta la stanza del termostato.";
  }

  /* ------------------------------ azioni ------------------------------ */

  _defaults() {
    const d = new Date();
    d.setDate(d.getDate() + Number(this._config.default_days));
    return {
      date: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`,
      time: "18:00",
      temp: Number(this._config.default_temp),
    };
  }

  _safeRead() {
    try { return this._read(); } catch (e) { return this._form; }
  }

  _read() {
    const r = this.shadowRoot;
    return {
      date: r.querySelector("#date").value,
      time: r.querySelector("#time").value,
      temp: Number(String(r.querySelector("#temp").value).replace(",", ".")),
    };
  }

  _onChange(e) {
    const pick = e.target.closest('[data-act="pick"]');
    if (!pick || pick.value === this._entity) return;
    this._form = this._read();
    this._entity = pick.value;
    this._msg = null;
    this._render();
  }

  async _onClick(e) {
    const el = e.target.closest("[data-act]");
    if (!el || el.disabled || this._busy || el.tagName === "SELECT") return;
    const act = el.dataset.act;
    if (act === "step") {
      this._form = this._read();
      this._form.temp = Math.min(30.5, Math.max(4.5, this._form.temp + Number(el.dataset.d)));
      return this._render();
    }
    if (act === "start") {
      const f = this._read();
      this._form = f;
      if (!f.date || !f.time) { this._msg = { err: true, t: "Indica data e ora di fine" }; return this._render(); }
      const [h, m] = f.time.split(":").map(Number);   // risoluzione del protocollo: mezz'ora
      const time = `${pad(h)}:${m >= 30 ? "30" : "00"}:00`;
      await this._run("max", "set_vacation", { entity_id: this._entity, temperature: f.temp, until: `${f.date} ${time}` },
        "Vacanza impostata");
    }
    if (act === "cancel") {
      await this._run("climate", "set_hvac_mode", { entity_id: this._entity, hvac_mode: "auto" },
        "Vacanza annullata: torna al programma");
    }
  }

  async _run(domain, service, data, ok) {
    this._busy = true;
    this._msg = { err: false, t: "Invio ai dispositivi…" };
    this._render();
    try {
      await this._hass.callService(domain, service, data);
      this._msg = { err: false, t: ok };
    } catch (e) {
      this._msg = { err: true, t: e.message || String(e) };
    }
    this._busy = false;
    this._render();
  }

  _fmtUntil(iso) {
    try {
      return new Date(iso).toLocaleString(this._hass.locale && this._hass.locale.language, {
        weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
      });
    } catch (e) { return iso; }
  }

  /* ------------------------------ rendering ------------------------------ */

  _render() {
    if (!this._config || !this._hass) return;
    const st = this._entity && this._hass.states[this._entity];
    const isCube = this._entity && this._dev(this._entity).model === "MAX! Cube";
    const title = "Vacanza";
    const active = st && st.attributes.preset_mode === "vacation";
    const until = st && st.attributes.vacation_until;
    const f = this._form || this._defaults();
    const dis = this._busy || !st || st.state === "unavailable" ? "disabled" : "";
    const perRoom = this._config.one_per_room !== false && !isCube;
    const roomName = perRoom ? (this._choices().find((x) => x.id === this._entity) || {}).label : null;
    const where = st ? esc(isCube ? "Tutta la casa" : (roomName || st.attributes.friendly_name || this._entity)) : "";

    const status = !st
      ? `<div class="state err">Entità non trovata</div>`
      : active
        ? `<div class="state on"><span class="dot"></span>${where}: in vacanza a <b>${esc(st.attributes.temperature ?? "?")} °C</b>${until ? ` fino a <b>${esc(this._fmtUntil(until))}</b>` : ""}</div>`
        : `<div class="state">${where}: vacanza non attiva${isCube ? " (o non uguale in tutte le stanze)" : ""}</div>`;

    this.shadowRoot.innerHTML = `
      <style>
        ha-card { padding:16px; }
        .head { display:flex; align-items:center; gap:10px; margin-bottom:10px; flex-wrap:wrap; }
        h2 { margin:0; font-size:1.15rem; font-weight:500; color:var(--primary-text-color); flex:1; min-width:6em; }
        .pick { font:inherit; font-size:.85rem; color:var(--primary-text-color); background:var(--secondary-background-color); border:1px solid var(--divider-color); border-radius:8px; padding:6px 8px; min-height:34px; max-width:14em; }
        .state { color:var(--secondary-text-color); margin-bottom:4px; display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
        .state.on { color:var(--primary-text-color); }
        .state.err { color:var(--error-color,#db4437); }
        .scope { font-size:.8rem; color:var(--secondary-text-color); margin-bottom:12px; }
        .dot { width:10px; height:10px; border-radius:50%; background:var(--primary-color); }
        .row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-bottom:10px; }
        label { font-size:.85rem; color:var(--secondary-text-color); min-width:5em; }
        input { font:inherit; color:var(--primary-text-color); background:var(--card-background-color); border:1px solid var(--divider-color); border-radius:8px; padding:6px 8px; min-height:34px; }
        #temp { width:4.6em; text-align:center; }
        button { font:inherit; font-size:.85rem; cursor:pointer; color:var(--primary-text-color); background:var(--secondary-background-color); border:1px solid var(--divider-color); border-radius:8px; padding:6px 12px; min-height:34px; }
        button.icon { min-width:34px; padding:6px 0; }
        button.primary { background:var(--primary-color); color:var(--text-primary-color,#fff); border-color:transparent; }
        button:disabled, select:disabled { opacity:.4; cursor:default; }
        .msg { font-size:.85rem; color:var(--secondary-text-color); margin-top:4px; }
        .msg.err { color:var(--error-color,#db4437); }
      </style>
      <ha-card>
        <div class="head"><h2>${title}</h2>${this._selectorHtml(this._busy ? "disabled" : "")}</div>
        ${status}
        <div class="scope">${this._scopeText(st)}</div>
        <div class="row"><label for="date">Fine</label>
          <input id="date" type="date" value="${esc(f.date)}" ${dis}>
          <input id="time" type="time" step="1800" value="${esc(f.time)}" ${dis}></div>
        <div class="row"><label for="temp">Temperatura</label>
          <button class="icon" data-act="step" data-d="-0.5" ${dis} aria-label="Meno 0,5 gradi">−</button>
          <input id="temp" type="number" min="4.5" max="30.5" step="0.5" value="${esc(f.temp)}" ${dis}>
          <button class="icon" data-act="step" data-d="0.5" ${dis} aria-label="Più 0,5 gradi">+</button> °C</div>
        <div class="row">
          <button class="primary" data-act="start" ${dis}>${active ? "Aggiorna vacanza" : "Avvia vacanza"}</button>
          ${active ? `<button data-act="cancel" ${dis}>Annulla vacanza</button>` : ""}
        </div>
        ${this._msg ? `<div class="msg ${this._msg.err ? "err" : ""}">${esc(this._msg.t)}</div>` : ""}
      </ha-card>`;
  }
}

if (!customElements.get("max-vacation-card")) {
  customElements.define("max-vacation-card", MaxVacationCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "max-vacation-card",
    name: "MAX! Vacation Card",
    preview: true,
    description: "Avvia, mostra e annulla la modalità vacanza: tutta la casa o una stanza (tramite i suoi termostati).",
  });
}
