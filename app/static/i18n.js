/* DailyFit i18n Core
 * 4-tier language detection & switching:
 *   1. URL prefix (/en/... or /zh/...)
 *   2. Persisted user preference (localStorage + cookie)
 *   3. Browser language preference (navigator.languages / Accept-Language meta)
 *   4. Global default fallback ("en")
 *
 * Adding future languages (e.g. es, fr):
 *   1. Add app/static/locales/es.js registering window.DailyFitLocales.es
 *   2. Add "es" to SUPPORTED_LOCALES below and in app/i18n.py
 */
(function (global) {
  "use strict";

  var STORAGE_KEY = "dailyfit-lang";
  var COOKIE_NAME = "dailyfit_lang";
  var SUPPORTED_LOCALES = ["zh", "en"];
  var DEFAULT_LOCALE = "en";
  var HTML_LANG_MAP = { zh: "zh-CN", en: "en" };
  var LOCALE_LABELS = { zh: "中文", en: "English" };

  var MONTH_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var WEEKDAY_ZH = ["日", "一", "二", "三", "四", "五", "六"];
  var WEEKDAY_EN = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  function normalizeLocale(raw) {
    if (!raw || typeof raw !== "string") return null;
    var primary = raw.trim().toLowerCase().replace("_", "-").split("-")[0];
    return SUPPORTED_LOCALES.indexOf(primary) !== -1 ? primary : null;
  }

  function readPathLocale() {
    try {
      var pathname = (global.location && global.location.pathname) || "/";
      var match = /^\/([a-z]{2})(?:\/|$)/i.exec(pathname);
      return match ? normalizeLocale(match[1]) : null;
    } catch (_) {
      return null;
    }
  }

  function readCookieLocale() {
    try {
      var cookies = (global.document && global.document.cookie) || "";
      var parts = cookies.split(";");
      for (var i = 0; i < parts.length; i++) {
        var kv = parts[i].trim().split("=");
        if (kv[0] === COOKIE_NAME && kv[1]) {
          return normalizeLocale(decodeURIComponent(kv[1]));
        }
      }
    } catch (_) {}
    return null;
  }

  function readStoredLocale() {
    try {
      var saved = global.localStorage && global.localStorage.getItem(STORAGE_KEY);
      var norm = normalizeLocale(saved);
      if (norm) return norm;
    } catch (_) {}
    return readCookieLocale();
  }

  function readBrowserLocale() {
    try {
      var nav = global.navigator;
      if (nav) {
        var langs = Array.isArray(nav.languages) && nav.languages.length
          ? nav.languages
          : nav.language ? [nav.language] : [];
        for (var i = 0; i < langs.length; i++) {
          var norm = normalizeLocale(langs[i]);
          if (norm) return norm;
        }
      }
    } catch (_) {}
    try {
      var meta = global.document && global.document.querySelector('meta[name="dailyfit-detected-lang"]');
      if (meta && meta.content) {
        var fromMeta = normalizeLocale(meta.content);
        if (fromMeta) return fromMeta;
      }
    } catch (_) {}
    return null;
  }

  function detectInitialLocale() {
    return readPathLocale() || readStoredLocale() || readBrowserLocale() || DEFAULT_LOCALE;
  }

  var currentLang = detectInitialLocale();

  function getCatalog(lang) {
    var locales = global.DailyFitLocales || {};
    return locales[lang] || locales[DEFAULT_LOCALE] || locales.zh || {};
  }

  function interpolate(str, vars) {
    if (!vars || typeof str !== "string") return str;
    return str.replace(/\{([a-zA-Z0-9_]+)\}/g, function (match, key) {
      return Object.prototype.hasOwnProperty.call(vars, key) && vars[key] != null
        ? String(vars[key])
        : match;
    });
  }

  function t(key, vars) {
    var locales = global.DailyFitLocales || {};
    var cat = locales[currentLang];
    var val = cat && Object.prototype.hasOwnProperty.call(cat, key) ? cat[key] : undefined;
    if (val === undefined && locales.en && Object.prototype.hasOwnProperty.call(locales.en, key)) {
      val = locales.en[key];
    }
    if (val === undefined && locales.zh && Object.prototype.hasOwnProperty.call(locales.zh, key)) {
      val = locales.zh[key];
    }
    if (val === undefined) return key;
    return interpolate(String(val), vars);
  }

  function persistLocale(lang) {
    try {
      if (global.localStorage) global.localStorage.setItem(STORAGE_KEY, lang);
    } catch (_) {}
    try {
      if (global.document) {
        global.document.cookie = COOKIE_NAME + "=" + encodeURIComponent(lang) + "; path=/; max-age=31536000; SameSite=Lax";
      }
    } catch (_) {}
  }

  function pageHref(path, lang) {
    var targetLang = lang || currentLang;
    var clean = String(path || "/");
    if (/^https?:\/\//i.test(clean)) return clean;
    var hashIdx = clean.indexOf("#");
    var hash = hashIdx >= 0 ? clean.slice(hashIdx) : "";
    var base = hashIdx >= 0 ? clean.slice(0, hashIdx) : clean;
    base = base.replace(/^\/(?:en|zh)(?:\/|$)/i, "/");
    if (!base.startsWith("/")) base = "/" + base;
    if (base === "/") return "/" + targetLang + "/" + hash;
    return "/" + targetLang + base + hash;
  }

  function syncDocumentMeta() {
    var doc = global.document;
    if (!doc) return;
    var root = doc.documentElement;
    if (root) {
      root.lang = HTML_LANG_MAP[currentLang] || "en";
      root.dataset.lang = currentLang;
    }
    var pageKey = root && root.dataset && root.dataset.pageKey;
    if (pageKey) {
      var titleKey = "meta." + pageKey + ".title";
      var descKey = "meta." + pageKey + ".desc";
      var nextTitle = t(titleKey);
      if (nextTitle !== titleKey) doc.title = nextTitle;
      var descMeta = doc.querySelector('meta[name="description"]');
      var nextDesc = t(descKey);
      if (descMeta && nextDesc !== descKey) descMeta.setAttribute("content", nextDesc);
    }
  }

  function updateSwitcherButtons(root) {
    var doc = root || global.document;
    if (!doc || !doc.querySelectorAll) return;
    var btns = doc.querySelectorAll("[data-lang-choice]");
    for (var i = 0; i < btns.length; i++) {
      var isCurrent = btns[i].dataset.langChoice === currentLang;
      btns[i].setAttribute("aria-pressed", String(isCurrent));
    }
  }

  function applyDom(root) {
    var doc = root || global.document;
    if (!doc || !doc.querySelectorAll) return;

    var textNodes = doc.querySelectorAll("[data-i18n]");
    for (var i = 0; i < textNodes.length; i++) {
      var el = textNodes[i];
      var key = el.getAttribute("data-i18n");
      if (key) el.textContent = t(key);
    }

    var htmlNodes = doc.querySelectorAll("[data-i18n-html]");
    for (var j = 0; j < htmlNodes.length; j++) {
      var hEl = htmlNodes[j];
      var hKey = hEl.getAttribute("data-i18n-html");
      if (hKey) hEl.innerHTML = t(hKey);
    }

    var ariaNodes = doc.querySelectorAll("[data-i18n-aria]");
    for (var k = 0; k < ariaNodes.length; k++) {
      var aEl = ariaNodes[k];
      var aKey = aEl.getAttribute("data-i18n-aria");
      if (aKey) aEl.setAttribute("aria-label", t(aKey));
    }

    var placeholderNodes = doc.querySelectorAll("[data-i18n-placeholder]");
    for (var p = 0; p < placeholderNodes.length; p++) {
      var pEl = placeholderNodes[p];
      var pKey = pEl.getAttribute("data-i18n-placeholder");
      if (pKey) pEl.setAttribute("placeholder", t(pKey));
    }

    var titleNodes = doc.querySelectorAll("[data-i18n-title]");
    for (var ti = 0; ti < titleNodes.length; ti++) {
      var tEl = titleNodes[ti];
      var tKey = tEl.getAttribute("data-i18n-title");
      if (tKey) tEl.setAttribute("title", t(tKey));
    }

    var linkNodes = doc.querySelectorAll("[data-i18n-href]");
    for (var li = 0; li < linkNodes.length; li++) {
      var lEl = linkNodes[li];
      var rawHref = lEl.getAttribute("data-i18n-href");
      if (rawHref) lEl.setAttribute("href", pageHref(rawHref, currentLang));
    }

    updateSwitcherButtons(doc);
  }

  function syncUrlPrefix(nextLang) {
    try {
      if (!global.location || !global.history || !global.history.replaceState) return;
      var pathname = global.location.pathname || "/";
      if (/^\/(?:en|zh)(?:\/|$)/i.test(pathname)) {
        var rest = pathname.replace(/^\/(?:en|zh)/i, "") || "/";
        var nextPath = "/" + nextLang + (rest.startsWith("/") ? rest : "/" + rest);
        var nextUrl = nextPath + (global.location.search || "") + (global.location.hash || "");
        global.history.replaceState(null, "", nextUrl);
      }
    } catch (_) {}
  }

  function setLang(nextLang, opts) {
    var norm = normalizeLocale(nextLang);
    if (!norm) return currentLang;
    var options = opts || {};
    var changed = norm !== currentLang;
    currentLang = norm;
    if (options.persist !== false) persistLocale(norm);
    if (options.syncUrl !== false) syncUrlPrefix(norm);
    syncDocumentMeta();
    applyDom();
    if (changed && typeof global.dispatchEvent === "function" && typeof global.CustomEvent === "function") {
      global.dispatchEvent(new global.CustomEvent("dailyfit:langchange", { detail: { lang: currentLang } }));
    }
    return currentLang;
  }

  function formatShortDate(dateStr) {
    if (!dateStr || String(dateStr).length < 10) return String(dateStr || "");
    var parts = String(dateStr).split("-");
    var m = Number(parts[1]);
    var d = Number(parts[2]);
    if (currentLang === "en") return (MONTH_EN[m - 1] || m) + " " + d;
    return m + "月" + d + "日";
  }

  function formatWeekday(dateStr) {
    if (!dateStr || String(dateStr).length < 10) return "";
    var day = new Date(dateStr + "T00:00:00").getDay();
    if (currentLang === "en") return WEEKDAY_EN[day] || "";
    return "周" + (WEEKDAY_ZH[day] || "");
  }

  function formatMonthYear(year, monthIndex) {
    if (currentLang === "en") return (MONTH_EN[monthIndex] || (monthIndex + 1)) + " " + year;
    return year + " · " + (monthIndex + 1) + " 月";
  }

  function formatMonthLong(year, monthIndex) {
    if (currentLang === "en") return (MONTH_EN[monthIndex] || (monthIndex + 1)) + " " + year;
    return year + "年" + (monthIndex + 1) + "月";
  }

  function formatNumber(n) {
    try {
      return Number(n).toLocaleString(currentLang === "en" ? "en-US" : "zh-CN");
    } catch (_) {
      return String(n);
    }
  }

  // Apply root attributes immediately in <head> to prevent FOUC
  syncDocumentMeta();

  if (global.addEventListener) {
    global.addEventListener("storage", function (event) {
      if (event.key !== null && event.key !== STORAGE_KEY) return;
      if (readPathLocale()) return; // URL prefix always takes precedence
      var next = readStoredLocale() || readBrowserLocale() || DEFAULT_LOCALE;
      setLang(next, { persist: false, syncUrl: false });
    });
  }

  if (global.document && global.document.addEventListener) {
    global.document.addEventListener("DOMContentLoaded", function () {
      syncDocumentMeta();
      applyDom();
      var buttons = global.document.querySelectorAll("[data-lang-choice]");
      for (var i = 0; i < buttons.length; i++) {
        (function (btn) {
          btn.addEventListener("click", function () {
            setLang(btn.dataset.langChoice);
          });
        })(buttons[i]);
      }
    });
  }

  global.DailyFitI18n = {
    STORAGE_KEY: STORAGE_KEY,
    COOKIE_NAME: COOKIE_NAME,
    SUPPORTED_LOCALES: SUPPORTED_LOCALES,
    DEFAULT_LOCALE: DEFAULT_LOCALE,
    LOCALE_LABELS: LOCALE_LABELS,
    lang: function () { return currentLang; },
    isEn: function () { return currentLang === "en"; },
    isZh: function () { return currentLang === "zh"; },
    t: t,
    setLang: setLang,
    applyDom: applyDom,
    pageHref: pageHref,
    normalizeLocale: normalizeLocale,
    formatShortDate: formatShortDate,
    formatWeekday: formatWeekday,
    formatMonthYear: formatMonthYear,
    formatMonthLong: formatMonthLong,
    formatNumber: formatNumber,
    getCatalog: getCatalog
  };
})(typeof window !== "undefined" ? window : globalThis);
