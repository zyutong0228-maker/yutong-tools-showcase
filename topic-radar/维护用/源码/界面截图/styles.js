// Computed-style extraction with "which rule wins" (selector + HTML line) per property.
const fs = require("fs");
const path = require("path");
const localWorkbench = path.join(__dirname, "site/workbench.html");
const SRC = fs.readFileSync(fs.existsSync(localWorkbench) ? localWorkbench : "/tmp/design-shots/site/workbench.html", "utf8");
const OVERRIDE_LINE = 2332; // second :root block

// Parse the single <style> block into an ordered list of style rules {sel, line, media}.
function parseRules() {
  const start = SRC.indexOf("<style>") + 7;
  const end = SRC.indexOf("</style>");
  const css = SRC.slice(start, end);
  const baseLine = SRC.slice(0, start).split("\n").length;
  const rules = [];
  let i = 0, prelude = "", preludeStart = 0;
  const stack = []; // {type:'media'|'skip'|'rule'}
  const lineAt = pos => baseLine + css.slice(0, pos).split("\n").length - 1;
  while (i < css.length) {
    const c = css[i];
    if (c === "/" && css[i + 1] === "*") { i = css.indexOf("*/", i + 2) + 2; continue; }
    if (c === '"' || c === "'") { const j = css.indexOf(c, i + 1); prelude += css.slice(i, j + 1); i = j + 1; continue; }
    const top = stack[stack.length - 1];
    if (top && (top.type === "rule" || top.type === "skip")) {
      if (c === "{") stack.push({type: "skip"});
      else if (c === "}") stack.pop();
      i++; prelude = ""; continue;
    }
    if (c === "{") {
      const p = prelude.trim();
      const firstNonWs = preludeStart;
      if (/^@(media|supports)/.test(p)) stack.push({type: "media", cond: p});
      else if (p.startsWith("@")) stack.push({type: "skip"});
      else { rules.push({sel: p.replace(/\s+/g, " "), line: lineAt(firstNonWs)}); stack.push({type: "rule"}); }
      prelude = ""; i++; continue;
    }
    if (c === "}") { stack.pop(); prelude = ""; i++; continue; }
    if (c === ";") { prelude = ""; i++; continue; }
    if (!prelude.trim() && /\S/.test(c)) preludeStart = i;
    prelude += c; i++;
  }
  return rules;
}
const SOURCE_RULES = parseRules();

const PROPS = ["display", "font-family", "font-size", "font-weight", "line-height", "letter-spacing", "color", "background-color", "background-image",
  "border-top", "border-right", "border-bottom", "border-left", "border-radius", "padding", "margin", "gap",
  "width", "height", "min-height", "box-shadow", "opacity", "text-overflow", "white-space", "position", "z-index", "backdrop-filter", "transition"];

// name -> selector. First visible match is measured. "inject" = HTML to inject if nothing matches.
const TARGETS = {
  "keywords-empty": {
    body: "body", topbar: ".topbar", "topbar-inner": ".topbar-inner", "brand-name": ".brand-name",
    "nav-tabs": ".nav-tabs", "nav-tab": ".nav-tab:not(.active)", "nav-tab-active": ".nav-tab.active",
    "nav-count": ".nav-tab .nav-count:not(.warm)", "nav-count-warm": ".nav-tab .nav-count.warm",
    container: "main.container", card: ".card.search-card", "list-card": ".card.list-card",
    "token-box": "#kw-box", "token-input": "#kw-input", "btn-primary (搜索视频)": "#kw-search-btn",
    "quick-kw": ".quick-kw", "seg (container)": "#kw-sort-seg", "seg-btn": "#kw-sort-seg .seg-btn:not(.active)",
    "seg-btn-active (warm)": "#kw-sort-seg .seg-btn.active", "seg-btn-active (cool, 发布时间)": "#kw-days-seg .seg-btn.active",
    "seg-btn (cool, normal)": "#kw-days-seg .seg-btn:not(.active)",
    "kw-caption": ".kw-caption", "number-input (kw-limit)": "#kw-limit", "date-input": ".date-input",
    checkbox: "#kw-select-all", "auto-download-check": "#kw-auto-download-label",
    "btn-danger-soft": ".btn-danger-soft", "btn-xs": ".btn.btn-xs", "status-pill": ".status-pill", "status-dot": ".status-pill .dot",
    "empty-state": "#kw-list .empty-state", "empty-icon": "#kw-list .empty-linear-icon", "empty-title": "#kw-list .empty-title",
    "short-filter": ".short-filter",
  },
  toast: {"toast (shown)": ".toast.show"},
  consent: {
    "modal-backdrop": "#consent-modal", modal: "#consent-modal .modal", "modal-head": "#consent-modal .modal-head",
    "modal-title": "#consent-modal .modal-head h3", "modal-close": "#consent-modal .modal-close",
    "modal-body": "#consent-modal .modal-body", "modal-foot": "#consent-modal .modal-foot",
    "modal-foot btn-primary": "#confirm-consent-btn", "modal-foot btn (secondary)": "#cancel-consent-btn",
  },
  progress: {
    "stage-bar": "#search-stage-bar", "stage-step": ".stage-step:not(.active):not(.done)", "stage-step-active": ".stage-step.active",
    "stage-step-done": ".stage-step.done", "progress-track": "#search-progress-bar >> parent", "progress-fill": "#search-progress-bar",
    "progress-headline": "#search-progress-headline", "progress-sub": "#search-progress-sub", "radar-box": "#search-radar-box",
  },
  "keywords-results": {
    "kw-chip": ".kw-chip", "kw-chip-dot": ".kw-chip .kw-chip-dot", "kw-chip remove ×": ".kw-chip button",
    "hit-chip": ".hit-chip:not(.active)", "hit-word-chip": ".hit-word-chip", "hit-group-label": ".hit-group-label",
    "video-row": "#kw-list .video-row", "video-row-selected": "#kw-list .video-row.selected",
    "row checkbox": "#kw-list .row-check", "v-thumbs": "#kw-list .v-thumbs", "v-thumb (cover button)": "#kw-list .v-thumb",
    "v-thumb-img": "#kw-list .v-thumb-img", "v-thumb img": "#kw-list .v-thumb-img img", "v-thumb-label": "#kw-list .v-thumb-label",
    "v-main": "#kw-list .v-main", "row field label (small)": "#kw-list .kw-text-line small",
    "row title": "#kw-list .kw-heading strong", "row meta (作者)": "#kw-list .v-meta", "row blogger-name": "#kw-list .v-meta .blogger-name",
    "row description": "#kw-list .kw-text-value.clamp-2", "row tag": "#kw-list .kw-tags [data-tag]", "tag-more": "#kw-list .tag-more:not([hidden])",
    "row duration": "#kw-list .kw-duration-line strong", "keyword highlight mark": "#kw-list mark.kw-hl",
    "v-metrics": "#kw-list .v-metrics", "hit-ratio-badge": "#kw-list .hit-ratio-badge", "kw-matched-chip": "#kw-list .kw-matched-chip",
    "metric-grid": "#kw-list .metric-grid", "metric-item": "#kw-list .metric-item:not(.active)", "metric-item-active": "#kw-list .metric-item.active",
    "metric-value": "#kw-list .metric-item:not(.active) .metric-value", "metric-icon": "#kw-list .metric-item svg",
    "v-actions": "#kw-list .v-actions", "btn (plain, 下载视频)": "#kw-list .v-actions [data-dl-video]", "btn-soft (出口播稿)": "#kw-list .v-actions .btn-soft",
    "task-state": "#kw-list .task-state", "task-state failed": "#kw-list .task-state.is-failed",
    pagination: ".list-pagination", "pager button": ".ui-pager button", "pager current": ".ui-pager button[aria-current]",
    "list-head-top": "#view-keywords .list-head-top", "list-selected-count": "#kw-selected-count",
    "btn-sm": ".btn.btn-sm", "btn (plain)": ".btn:not([class*=' btn-'])",
    "btn-muted-static": ".btn-muted-static",
  },
  pool: {
    "pool-layout": "#pool-layout", "pool-side": "#pool-side", "pool-side-tab": ".pool-side-tab:not(.active)", "pool-side-tab-active": ".pool-side-tab.active",
    "blogger-card": "#blogger-pool-list .blogger-card", "account-avatar": "#blogger-pool-list .account-avatar", "blogger-name": "#blogger-pool-list .blogger-name",
    "blogger-auth": "#blogger-pool-list .blogger-auth", "blogger-auth-icon": "#blogger-pool-list .blogger-auth-icon", "blogger-sub (备注)": "#blogger-pool-list .blogger-sub",
    "pool video-row": "#pool-video-list .video-row", "pool-metric-name": "#pool-video-list .pool-metric-name", "pool-refresh-report": "#pool-refresh-report",
    "pool result tab": "[data-pool-result]", "pool-sort seg-btn-active": "[data-pool-sort].active, [data-pool-video-sort].active",
  },
  downloads: {
    "dl-section-title (page heading)": ".dl-section-title.is-current", "dl-title-tab (inactive)": "#view-downloads .dl-title-tab:not(.is-current)",
    "queue seg-btn-active": "#queue-script-tab", "queue seg-btn": "#queue-video-tab",
    "dl-row": "#dl-active-list .dl-row", "dl-row-title": "#dl-active-list .dl-row-title", "dl-row-meta": "#dl-active-list .dl-row-meta",
    "running status (btn-soft span)": "#dl-active-list .dl-row-actions span.btn-soft", "btn-soft-warm (失败 tag)": "#dl-active-list .btn-soft-warm",
    "btn-primary xs (重试)": "#dl-active-list .btn-primary", "task-failed-msg": "#dl-active-list .task-failed-msg", "task-dismiss-btn": "#dl-active-list .task-dismiss-btn",
    "dl-active-stats": "#dl-active-stats",
  },
  library: {
    "dl-done-item": "#dl-done-list .dl-done-item:not(.active)", "dl-done-item-active": "#dl-done-list .dl-done-item.active",
    "dl-done-thumb": "#dl-done-list .dl-done-thumb", "dl-done-thumb img box": "#dl-done-list .dl-done-thumb .v-thumb-img",
    "dl-done-item-title": "#dl-done-list .dl-done-item-title", "dl-done-item-meta": "#dl-done-list .dl-done-item-meta",
    "dl-status-ok": "#dl-done-list .dl-status-ok", "dl-status-video": "#dl-done-list .dl-status-video", "dl-badge": ".dl-badge",
    "dl-badge-warn": ".dl-badge-warn", "dl-status-review-dot": ".dl-status-review-dot", "btn-done": ".btn-done",
    "library-sort seg-btn-active": "#library-sort-seg .active", "dl-done-reader": "#dl-done-reader", "dl-reader-title": ".dl-reader-title",
  },
  preview: {
    "vp backdrop": "#video-preview-modal", "vp-modal": "#video-preview-modal .vp-modal", "vp head": "#video-preview-modal .modal-head",
    "vp-title": "#vp-title", "vp-body": "#video-preview-modal .vp-body", "vp-media": "#vp-media", "vp video": "#vp-video", "vp-info": "#vp-info",
    "vp-meta": "#vp-info .vp-meta", "vp-metrics": "#vp-info .vp-metrics", "vp-metrics dd": "#vp-info .vp-metrics dd", "vp-section dt": "#vp-info .vp-section dt",
    "vp-tags span": "#vp-info .vp-tags span", "vp-draft-head": "#vp-info .vp-draft-head", "vp-draft-text": "#vp-draft-text",
  },
};

async function collectStyles(page, stateName) {
  const targets = TARGETS[stateName] || {};
  const result = await page.evaluate(({targets, PROPS, SOURCE_RULES, OVERRIDE_LINE, wantRoot}) => {
    const sheet = [...document.styleSheets].find(s => s.ownerNode && s.ownerNode.tagName === "STYLE");
    // flatten CSSOM style rules with media conditions, map to source lines sequentially
    const flat = [];
    const walk = (rules, media) => {
      for (const r of rules) {
        if (r instanceof CSSStyleRule) flat.push({rule: r, media});
        else if (r instanceof CSSMediaRule) walk(r.cssRules, [...media, r.conditionText]);
        else if (r instanceof CSSSupportsRule) walk(r.cssRules, media);
      }
    };
    walk(sheet.cssRules, []);
    const norm = s => s.replace(/\s+/g, "").replace(/"/g, "'").replace(/::?(before|after)/g, ":$1").toLowerCase();
    let ptr = 0;
    flat.forEach((f, order) => {
      f.order = order;
      const want = norm(f.rule.selectorText);
      for (let k = ptr; k < Math.min(SOURCE_RULES.length, ptr + 40); k++) {
        if (norm(SOURCE_RULES[k].sel) === want) { f.line = SOURCE_RULES[k].line; ptr = k + 1; return; }
      }
      f.line = null;
    });
    function specificity(sel) {
      let s = sel.replace(/:where\([^)]*\)/g, "");
      let a = 0, b = 0, c = 0;
      s = s.replace(/:(not|is|has)\(/g, " (");
      a += (s.match(/#[\w-]+/g) || []).length;
      b += (s.match(/\.[\w-]+|\[[^\]]+\]|:(?!:)[\w-]+/g) || []).length;
      c += (s.replace(/\[[^\]]+\]/g, "").match(/(^|[\s>+~(])[a-zA-Z][\w-]*/g) || []).length + (s.match(/::[\w-]+/g) || []).length;
      return a * 10000 + b * 100 + c;
    }
    const LONG = {
      "font-size": ["font-size", "font"], "font-weight": ["font-weight", "font"], "line-height": ["line-height", "font"], "font-family": ["font-family", "font"],
      "background-color": ["background-color", "background"], "background-image": ["background-image", "background"],
      "border-top": ["border-top", "border-top-color", "border-top-width", "border-top-style", "border", "border-color", "border-width", "border-style"],
      "border-right": ["border-right", "border-right-color", "border-right-width", "border", "border-color", "border-width", "border-style"],
      "border-bottom": ["border-bottom", "border-bottom-color", "border-bottom-width", "border", "border-color", "border-width", "border-style"],
      "border-left": ["border-left", "border-left-color", "border-left-width", "border", "border-color", "border-width", "border-style"],
      "border-radius": ["border-radius", "border-top-left-radius"], padding: ["padding", "padding-top", "padding-left"], margin: ["margin", "margin-top", "margin-left", "margin-bottom"],
      gap: ["gap", "column-gap", "row-gap"],
    };
    function winners(el) {
      const matching = [];
      for (const f of flat) {
        if (f.media.length && !f.media.every(m => matchMedia(m).matches)) continue;
        const parts = f.rule.selectorText.split(/,(?![^(]*\))/).map(x => x.trim()).filter(x => !x.includes("::") && !/:(hover|focus|active|focus-visible|focus-within)\b/.test(x));
        let best = -1;
        for (const p of parts) { try { if (el.matches(p)) best = Math.max(best, specificity(p)); } catch {} }
        if (best >= 0) matching.push({f, spec: best});
      }
      const out = {};
      for (const prop of PROPS) {
        const names = LONG[prop] || [prop];
        let win = null;
        for (const m of matching) {
          for (const n of names) {
            const v = m.f.rule.style.getPropertyValue(n);
            if (!v) continue;
            const imp = m.f.rule.style.getPropertyPriority(n) === "important" ? 1 : 0;
            const key = [imp, m.spec, m.f.order];
            if (!win || key[0] > win.key[0] || (key[0] === win.key[0] && (key[1] > win.key[1] || (key[1] === win.key[1] && key[2] > win.key[2]))))
              win = {key, sel: m.f.rule.selectorText, line: m.f.line, decl: `${n}: ${v}${imp ? " !important" : ""}`};
            break;
          }
        }
        const inlineNames = names.filter(n => el.style.getPropertyValue(n));
        if (inlineNames.length && !(win && win.key[0])) win = {sel: "[inline style attribute]", line: "inline", decl: `${inlineNames[0]}: ${el.style.getPropertyValue(inlineNames[0])}`};
        if (win) out[prop] = {selector: win.sel, line: win.line, block: win.line === "inline" ? "inline" : (win.line >= OVERRIDE_LINE ? "override(>=2332)" : "early(<2332)"), decl: win.decl};
      }
      return {matching: matching.map(m => ({selector: m.f.rule.selectorText, line: m.f.line, media: m.f.media.join(" and ") || undefined})), winners: out};
    }
    function find(sel) {
      if (sel.endsWith(">> parent")) {
        const el = document.querySelector(sel.replace(">> parent", "").trim());
        return el ? el.parentElement : null;
      }
      const all = [...document.querySelectorAll(sel)];
      return all.find(e => e.getClientRects().length && getComputedStyle(e).visibility !== "hidden") || all[0] || null;
    }
    const data = {};
    for (const [name, sel] of Object.entries(targets)) {
      const el = find(sel);
      if (!el) { data[name] = {selectorQueried: sel, found: false}; continue; }
      const cs = getComputedStyle(el);
      const computed = {};
      for (const p of PROPS) computed[p] = cs.getPropertyValue(p);
      const rect = el.getBoundingClientRect();
      const w = winners(el);
      data[name] = {
        selectorQueried: sel, found: true, visible: el.getClientRects().length > 0,
        element: `<${el.tagName.toLowerCase()}${el.id ? " id=\"" + el.id + "\"" : ""}${el.className && typeof el.className === "string" ? " class=\"" + el.className.trim() + "\"" : ""}>`,
        text: (el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 40),
        rect: {x: Math.round(rect.x), y: Math.round(rect.y), width: Math.round(rect.width * 10) / 10, height: Math.round(rect.height * 10) / 10},
        computed, winningRule: w.winners, allMatchingRules: w.matching,
      };
    }
    if (wantRoot) {
      const cs = getComputedStyle(document.documentElement);
      const names = new Set();
      for (const f of flat) if (f.rule.selectorText === ":root") for (const n of f.rule.style) if (n.startsWith("--")) names.add(n);
      const vars = {};
      for (const n of [...names].sort()) {
        const defs = flat.filter(f => f.rule.selectorText === ":root" && f.rule.style.getPropertyValue(n)).map(f => ({line: f.line, value: f.rule.style.getPropertyValue(n).trim()}));
        vars[n] = {resolved: cs.getPropertyValue(n).trim(), definedAt: defs, winnerLine: defs.length ? defs[defs.length - 1].line : null};
      }
      data.__rootCustomProperties = vars;
      data.__rootBlocks = flat.filter(f => f.rule.selectorText === ":root").map(f => ({line: f.line, count: [...f.rule.style].filter(n => n.startsWith("--")).length}));
      data.__unmappedRules = flat.filter(f => f.line == null).map(f => f.rule.selectorText).slice(0, 50);
      data.__viewport = {width: innerWidth, height: innerHeight, dpr: devicePixelRatio};
    }
    return data;
  }, {targets, PROPS, SOURCE_RULES, OVERRIDE_LINE, wantRoot: stateName === "keywords-empty"});
  const prefixed = {};
  for (const [k, v] of Object.entries(result)) prefixed[k.startsWith("__") ? k : `${stateName} / ${k}`] = v;
  return prefixed;
}
module.exports = {collectStyles, SOURCE_RULES};
