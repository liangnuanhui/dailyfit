/**
 * DailyFit Phase 2 — Social Share Card (Standalone Frontend Component)
 * Pure Vanilla JS + HTML5 Canvas 2D, zero external dependencies.
 * Exports: window.DailyFitShare = { openShareModal, renderShareCanvas }
 */
(function (global) {
  "use strict";

  var FONT_STACK =
    '"Barlow Condensed", "IBM Plex Sans", -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif';

  var ASPECT_SPECS = {
    "3:4": { width: 1080, height: 1440, label: "3:4 竖版", hint: "小红书 / 壁纸" },
    "1:1": { width: 1080, height: 1080, label: "1:1 方版", hint: "朋友圈" }
  };

  var PALETTES = {
    dark: {
      bg: "#0B0E14",
      bgGlow: "rgba(198, 241, 53, 0.14)",
      bgGlowSecondary: "rgba(56, 189, 248, 0.08)",
      gridLine: "rgba(255, 255, 255, 0.035)",
      cardBg: "#131924",
      cardBorder: "rgba(255, 255, 255, 0.09)",
      pillBg: "rgba(198, 241, 53, 0.14)",
      pillBorder: "rgba(198, 241, 53, 0.36)",
      pillText: "#D4F85A",
      streakBg: "rgba(251, 146, 60, 0.14)",
      streakBorder: "rgba(251, 146, 60, 0.38)",
      streakText: "#FDBA74",
      textPrimary: "#F5F7FA",
      textSecondary: "#9AA5B8",
      textMuted: "#68758A",
      accent: "#C6F135",
      divider: "rgba(255, 255, 255, 0.1)",
      bodyOutline: "rgba(148, 163, 184, 0.32)",
      bodyFill: "rgba(148, 163, 184, 0.08)",
      muscleHighlight: "#C6F135",
      muscleHighlightGlow: "rgba(198, 241, 53, 0.32)",
      tagBg: "rgba(255, 255, 255, 0.06)",
      tagBorder: "rgba(255, 255, 255, 0.12)",
      tagText: "#E2E8F0",
      watermark: "rgba(148, 163, 184, 0.62)"
    },
    light: {
      bg: "#F6F7F9",
      bgGlow: "rgba(15, 118, 110, 0.10)",
      bgGlowSecondary: "rgba(14, 165, 233, 0.07)",
      gridLine: "rgba(15, 23, 42, 0.04)",
      cardBg: "#FFFFFF",
      cardBorder: "rgba(15, 23, 42, 0.09)",
      pillBg: "rgba(15, 118, 110, 0.10)",
      pillBorder: "rgba(15, 118, 110, 0.28)",
      pillText: "#0F766E",
      streakBg: "rgba(234, 88, 12, 0.10)",
      streakBorder: "rgba(234, 88, 12, 0.28)",
      streakText: "#C2410C",
      textPrimary: "#0F172A",
      textSecondary: "#475569",
      textMuted: "#7B8798",
      accent: "#0F766E",
      divider: "rgba(15, 23, 42, 0.10)",
      bodyOutline: "rgba(51, 65, 85, 0.34)",
      bodyFill: "rgba(51, 65, 85, 0.06)",
      muscleHighlight: "#0F766E",
      muscleHighlightGlow: "rgba(15, 118, 110, 0.24)",
      tagBg: "rgba(15, 23, 42, 0.045)",
      tagBorder: "rgba(15, 23, 42, 0.11)",
      tagText: "#1E293B",
      watermark: "rgba(71, 85, 105, 0.68)"
    }
  };

  function detectPageTheme() {
    var docEl = document.documentElement;
    var body = document.body;
    var attr =
      (docEl && docEl.getAttribute("data-theme")) ||
      (body && body.getAttribute("data-theme")) ||
      "";
    if (attr === "light" || attr === "dark") {
      return attr;
    }
    if (
      (docEl && docEl.classList.contains("theme-light")) ||
      (body && body.classList.contains("theme-light"))
    ) {
      return "light";
    }
    if (
      (docEl && docEl.classList.contains("theme-dark")) ||
      (body && body.classList.contains("theme-dark"))
    ) {
      return "dark";
    }
    if (
      global.matchMedia &&
      global.matchMedia("(prefers-color-scheme: light)").matches
    ) {
      return "light";
    }
    return "dark";
  }

  function sanitizeDateForFilename(dateStr) {
    var raw = String(dateStr || "").trim();
    var match = raw.match(/(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/);
    if (match) {
      var yyyy = match[1];
      var mm = match[2].length === 1 ? "0" + match[2] : match[2];
      var dd = match[3].length === 1 ? "0" + match[3] : match[3];
      return yyyy + "-" + mm + "-" + dd;
    }
    var now = new Date();
    var y = String(now.getFullYear());
    var m = String(now.getMonth() + 1).padStart(2, "0");
    var d = String(now.getDate()).padStart(2, "0");
    return y + "-" + m + "-" + d;
  }

  function normalizePayload(payload) {
    var src = payload && typeof payload === "object" ? payload : {};
    var theme =
      src.theme === "light" || src.theme === "dark"
        ? src.theme
        : detectPageTheme();
    return {
      date: String(src.date || sanitizeDateForFilename("")).trim(),
      weekday: String(src.weekday || "").trim(),
      mainTitles: Array.isArray(src.mainTitles)
        ? src.mainTitles.map(function (s) { return String(s || "").trim(); }).filter(Boolean)
        : [],
      extraTitles: Array.isArray(src.extraTitles)
        ? src.extraTitles.map(function (s) { return String(s || "").trim(); }).filter(Boolean)
        : [],
      totalMinutes: Number.isFinite(Number(src.totalMinutes))
        ? Math.max(0, Math.round(Number(src.totalMinutes)))
        : 0,
      progressLabel: String(src.progressLabel || "").trim(),
      streakDays: Number.isFinite(Number(src.streakDays))
        ? Math.max(0, Math.round(Number(src.streakDays)))
        : 0,
      muscles: Array.isArray(src.muscles)
        ? src.muscles.map(function (s) { return String(s || "").trim(); }).filter(Boolean)
        : [],
      nickname: String(src.nickname || "").trim(),
      theme: theme
    };
  }

  function makeFont(weight, sizePx) {
    return weight + " " + sizePx + "px " + FONT_STACK;
  }

  function drawRoundedRect(ctx, x, y, w, h, r) {
    var radius = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.lineTo(x + w - radius, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + radius);
    ctx.lineTo(x + w, y + h - radius);
    ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h);
    ctx.lineTo(x + radius, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - radius);
    ctx.lineTo(x, y + radius);
    ctx.quadraticCurveTo(x, y, x + radius, y);
    ctx.closePath();
  }

  function truncateWithEllipsis(ctx, text, maxWidth) {
    if (ctx.measureText(text).width <= maxWidth) {
      return text;
    }
    var ellipsis = "…";
    var chars = Array.from(text);
    while (chars.length > 0) {
      chars.pop();
      var test = chars.join("").trimEnd() + ellipsis;
      if (ctx.measureText(test).width <= maxWidth) {
        return test;
      }
    }
    return ellipsis;
  }

  function wrapTextLines(ctx, text, maxWidth, maxLines) {
    var str = String(text || "").replace(/\s+/g, " ").trim();
    if (!str) return [];
    if (ctx.measureText(str).width <= maxWidth) {
      return [str];
    }

    var chars = Array.from(str);
    var lines = [];
    var current = "";

    for (var i = 0; i < chars.length; i++) {
      var ch = chars[i];
      var candidate = current + ch;
      if (ctx.measureText(candidate).width <= maxWidth || current.length === 0) {
        current = candidate;
      } else {
        lines.push(current.trimEnd());
        current = ch === " " ? "" : ch;
        if (lines.length === maxLines - 1) {
          var rest = (current + chars.slice(i + 1).join("")).trim();
          lines.push(truncateWithEllipsis(ctx, rest, maxWidth));
          return lines;
        }
      }
    }

    if (current.trim().length > 0) {
      lines.push(truncateWithEllipsis(ctx, current.trim(), maxWidth));
    }
    return lines.slice(0, maxLines);
  }

  function drawPill(ctx, x, y, text, opts) {
    var padX = opts.padX || 22;
    var height = opts.height || 44;
    var fontSize = opts.fontSize || 24;
    var fontWeight = opts.fontWeight || 600;
    ctx.save();
    ctx.font = makeFont(fontWeight, fontSize);
    var textW = ctx.measureText(text).width;
    var maxW = opts.maxWidth || 9999;
    var displayText = text;
    if (textW + padX * 2 > maxW) {
      displayText = truncateWithEllipsis(ctx, text, Math.max(40, maxW - padX * 2));
      textW = ctx.measureText(displayText).width;
    }
    var pillW = textW + padX * 2;
    var drawX = opts.alignRight ? x - pillW : x;

    drawRoundedRect(ctx, drawX, y, pillW, height, height / 2);
    ctx.fillStyle = opts.bg;
    ctx.fill();
    if (opts.border) {
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = opts.border;
      ctx.stroke();
    }

    ctx.fillStyle = opts.color;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(displayText, drawX + padX, y + height / 2 + 1);
    ctx.restore();
    return { x: drawX, width: pillW, height: height };
  }

  function matchMuscleZones(muscles) {
    var zones = {
      shoulders: false,
      chest: false,
      back: false,
      arms: false,
      core: false,
      glutes: false,
      legs: false
    };
    muscles.forEach(function (raw) {
      var m = raw.toLowerCase();
      if (/肩|三角|shoulder|delt/.test(m)) zones.shoulders = true;
      if (/胸|胸大|chest|pec/.test(m)) zones.chest = true;
      if (/背|背阔|斜方|竖脊|back|lat|trap/.test(m)) zones.back = true;
      if (/臂|二头|三头|前臂|arm|bicep|tricep|forearm/.test(m)) zones.arms = true;
      if (/核|腹|腰|core|ab|oblique/.test(m)) zones.core = true;
      if (/臀|髋|glute|hip/.test(m)) zones.glutes = true;
      if (/腿|股四|腘绳|大腿|小腿|下肢|leg|quad|hamstring|calf|calves/.test(m)) {
        zones.legs = true;
      }
      if (/全身|full/.test(m)) {
        zones.shoulders = true;
        zones.chest = true;
        zones.back = true;
        zones.core = true;
        zones.legs = true;
      }
    });
    return zones;
  }

  function drawMuscleGraphic(ctx, rect, muscles, palette, theme) {
    var viz = global.DailyFitViz;
    if (viz && typeof viz.drawMuscleCanvas === "function") {
      try {
        ctx.save();
        viz.drawMuscleCanvas(ctx, {
          x: rect.x,
          y: rect.y,
          width: rect.width,
          height: rect.height,
          muscles: muscles,
          theme: theme
        });
        ctx.restore();
        return;
      } catch (_err) {
        // Fall back to native geometric silhouette
      }
    }

    var zones = matchMuscleZones(muscles);
    var cx = rect.x + rect.width / 2;
    var cy = rect.y + rect.height / 2;
    var scale = Math.min(rect.width / 150, rect.height / 190);

    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale(scale, scale);

    ctx.strokeStyle = palette.divider;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(-64, 0);
    ctx.lineTo(64, 0);
    ctx.moveTo(0, -84);
    ctx.lineTo(0, 84);
    ctx.stroke();

    function drawPart(pathFn, active) {
      ctx.save();
      pathFn();
      if (active) {
        ctx.shadowColor = palette.muscleHighlightGlow;
        ctx.shadowBlur = 16;
        ctx.fillStyle = palette.muscleHighlight;
        ctx.fill();
        ctx.strokeStyle = palette.muscleHighlight;
        ctx.lineWidth = 1.8;
        ctx.stroke();
      } else {
        ctx.fillStyle = palette.bodyFill;
        ctx.fill();
        ctx.strokeStyle = palette.bodyOutline;
        ctx.lineWidth = 1.6;
        ctx.stroke();
      }
      ctx.restore();
    }

    drawPart(function () {
      ctx.beginPath();
      ctx.arc(0, -68, 12, 0, Math.PI * 2);
    }, false);

    drawPart(function () {
      ctx.beginPath();
      ctx.ellipse(-28, -42, 11, 8, -0.25, 0, Math.PI * 2);
    }, zones.shoulders);
    drawPart(function () {
      ctx.beginPath();
      ctx.ellipse(28, -42, 11, 8, 0.25, 0, Math.PI * 2);
    }, zones.shoulders);

    drawPart(function () {
      drawRoundedRect(ctx, -20, -48, 40, 26, 8);
    }, zones.chest || zones.back);

    drawPart(function () {
      drawRoundedRect(ctx, -16, -18, 32, 26, 7);
    }, zones.core);

    drawPart(function () {
      drawRoundedRect(ctx, -19, 12, 38, 15, 7);
    }, zones.glutes);

    drawPart(function () {
      drawRoundedRect(ctx, -43, -32, 12, 46, 6);
    }, zones.arms);
    drawPart(function () {
      drawRoundedRect(ctx, 31, -32, 12, 46, 6);
    }, zones.arms);

    drawPart(function () {
      drawRoundedRect(ctx, -19, 31, 16, 52, 7);
    }, zones.legs);
    drawPart(function () {
      drawRoundedRect(ctx, 3, 31, 16, 52, 7);
    }, zones.legs);

    ctx.restore();
  }

  function renderShareCanvas(payload, options) {
    var data = normalizePayload(payload);
    var opts = options && typeof options === "object" ? options : {};
    var aspect = opts.aspect === "1:1" ? "1:1" : "3:4";
    var theme =
      opts.theme === "light" || opts.theme === "dark" ? opts.theme : data.theme;
    var showNickname = opts.showNickname !== false;
    var showStreak = opts.showStreak !== false;

    var spec = ASPECT_SPECS[aspect];
    var W = spec.width;
    var H = spec.height;
    var isSquare = aspect === "1:1";
    var palette = PALETTES[theme] || PALETTES.dark;

    var canvas = opts.canvas || document.createElement("canvas");
    canvas.width = W;
    canvas.height = H;
    var ctx = canvas.getContext("2d");

    ctx.fillStyle = palette.bg;
    ctx.fillRect(0, 0, W, H);

    var glow1 = ctx.createRadialGradient(W * 0.88, H * 0.08, 20, W * 0.88, H * 0.08, W * 0.72);
    glow1.addColorStop(0, palette.bgGlow);
    glow1.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = glow1;
    ctx.fillRect(0, 0, W, H);

    var glow2 = ctx.createRadialGradient(W * 0.12, H * 0.92, 20, W * 0.12, H * 0.92, W * 0.65);
    glow2.addColorStop(0, palette.bgGlowSecondary);
    glow2.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = glow2;
    ctx.fillRect(0, 0, W, H);

    ctx.save();
    ctx.strokeStyle = palette.gridLine;
    ctx.lineWidth = 1;
    var gridStep = 72;
    for (var gx = gridStep; gx < W; gx += gridStep) {
      ctx.beginPath();
      ctx.moveTo(gx, 0);
      ctx.lineTo(gx, H);
      ctx.stroke();
    }
    for (var gy = gridStep; gy < H; gy += gridStep) {
      ctx.beginPath();
      ctx.moveTo(0, gy);
      ctx.lineTo(W, gy);
      ctx.stroke();
    }
    ctx.restore();

    ctx.fillStyle = palette.accent;
    ctx.fillRect(0, 0, W, 10);

    var padX = 72;
    var contentW = W - padX * 2;
    var cursorY = isSquare ? 66 : 82;

    ctx.save();
    ctx.font = makeFont(700, 22);
    ctx.fillStyle = palette.accent;
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillText("DAILYFIT  //  TRAINING LOG", padX, cursorY);

    if (showStreak && data.streakDays > 0) {
      drawPill(ctx, W - padX, cursorY - 8, "连续打卡 " + data.streakDays + " 天", {
        alignRight: true,
        height: 44,
        padX: 22,
        fontSize: 22,
        fontWeight: 700,
        bg: palette.streakBg,
        border: palette.streakBorder,
        color: palette.streakText
      });
    }
    ctx.restore();

    cursorY += isSquare ? 42 : 50;

    ctx.save();
    ctx.font = makeFont(700, isSquare ? 46 : 54);
    ctx.fillStyle = palette.textPrimary;
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    var dateLine = data.weekday ? data.date + "  ·  " + data.weekday : data.date;
    ctx.fillText(truncateWithEllipsis(ctx, dateLine, contentW * 0.68), padX, cursorY);

    if (showNickname && data.nickname) {
      ctx.font = makeFont(600, 26);
      ctx.fillStyle = palette.textSecondary;
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      var nickText = "@" + data.nickname;
      var centerY = cursorY + (isSquare ? 26 : 30);
      var label = truncateWithEllipsis(ctx, nickText, contentW * 0.3 - (opts.avatar ? 60 : 0));
      if (opts.avatar) {
        var centerX = W - padX - ctx.measureText(label).width - 36;
        ctx.save();
        ctx.beginPath();
        ctx.arc(centerX, centerY, 24, 0, Math.PI * 2);
        ctx.clip();
        ctx.drawImage(opts.avatar, centerX - 24, centerY - 24, 48, 48);
        ctx.restore();
      }
      ctx.fillText(
        label,
        W - padX,
        centerY
      );
    }
    ctx.restore();

    cursorY += isSquare ? 72 : 90;

    var heroH = isSquare ? 196 : 244;
    ctx.save();
    drawRoundedRect(ctx, padX, cursorY, contentW, heroH, 28);
    ctx.fillStyle = palette.cardBg;
    ctx.fill();
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = palette.cardBorder;
    ctx.stroke();

    drawRoundedRect(ctx, padX + 28, cursorY + 32, 7, heroH - 64, 4);
    ctx.fillStyle = palette.accent;
    ctx.fill();

    var metricX = padX + 58;
    ctx.font = makeFont(600, 22);
    ctx.fillStyle = palette.textMuted;
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillText("TOTAL DURATION · 总训练时长", metricX, cursorY + (isSquare ? 26 : 34));

    var minStr = String(data.totalMinutes);
    var numSize = isSquare ? 116 : 146;
    ctx.font = makeFont(800, numSize);
    ctx.fillStyle = palette.textPrimary;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    var numBaseY = cursorY + heroH - (isSquare ? 34 : 42);
    ctx.fillText(minStr, metricX, numBaseY);

    var numW = ctx.measureText(minStr).width;
    ctx.font = makeFont(700, isSquare ? 34 : 40);
    ctx.fillStyle = palette.accent;
    ctx.fillText("MIN", metricX + numW + 16, numBaseY - 8);

    if (data.progressLabel) {
      drawPill(ctx, padX + contentW - 32, cursorY + (isSquare ? 34 : 44), data.progressLabel, {
        alignRight: true,
        height: 48,
        padX: 24,
        fontSize: 24,
        fontWeight: 700,
        maxWidth: contentW * 0.44,
        bg: palette.pillBg,
        border: palette.pillBorder,
        color: palette.pillText
      });
    }

    ctx.font = makeFont(600, 22);
    ctx.fillStyle = palette.textSecondary;
    ctx.textAlign = "right";
    ctx.textBaseline = "alphabetic";
    var countSummary =
      "主练 " +
      data.mainTitles.length +
      " 项" +
      (data.extraTitles.length > 0 ? "  ·  附加 " + data.extraTitles.length + " 项" : "");
    ctx.fillText(countSummary, padX + contentW - 34, numBaseY - 10);
    ctx.restore();

    cursorY += heroH + (isSquare ? 24 : 32);

    var footerReserve = isSquare ? 78 : 92;
    var musclePanelH = isSquare ? 198 : 254;
    var listPanelH = H - footerReserve - musclePanelH - cursorY - (isSquare ? 24 : 32);

    ctx.save();
    drawRoundedRect(ctx, padX, cursorY, contentW, listPanelH, 28);
    ctx.fillStyle = palette.cardBg;
    ctx.fill();
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = palette.cardBorder;
    ctx.stroke();

    var innerX = padX + 36;
    var innerW = contentW - 72;
    var listY = cursorY + (isSquare ? 26 : 34);
    var listMaxY = cursorY + listPanelH - 22;

    ctx.font = makeFont(700, 21);
    ctx.fillStyle = palette.textMuted;
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillText("WORKOUT SESSIONS · 训练内容", innerX, listY);
    listY += isSquare ? 36 : 44;

    var titleFontSize = isSquare ? 30 : 34;
    var titleLineH = isSquare ? 40 : 46;
    var itemGap = isSquare ? 14 : 18;
    var maxLinesPerTitle = isSquare ? 1 : 2;

    var mainList = data.mainTitles.length > 0 ? data.mainTitles : ["今日自主训练已完成"];
    var drawnMain = 0;

    for (var mIdx = 0; mIdx < mainList.length; mIdx++) {
      ctx.font = makeFont(600, titleFontSize);
      var wrapped = wrapTextLines(ctx, mainList[mIdx], innerW - 34, maxLinesPerTitle);
      var blockH = wrapped.length * titleLineH;

      var extraReserve = data.extraTitles.length > 0 ? (isSquare ? 72 : 96) : 0;
      if (listY + blockH > listMaxY - extraReserve) {
        var remaining = mainList.length - drawnMain;
        if (remaining > 0 && listY + 34 <= listMaxY - extraReserve) {
          ctx.font = makeFont(600, 24);
          ctx.fillStyle = palette.textMuted;
          ctx.fillText("… 及另外 " + remaining + " 项主训练", innerX + 32, listY);
          listY += 36;
        }
        break;
      }

      ctx.fillStyle = palette.accent;
      ctx.beginPath();
      ctx.arc(innerX + 8, listY + titleLineH * 0.46, 5.5, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = palette.textPrimary;
      ctx.textAlign = "left";
      ctx.textBaseline = "top";
      for (var li = 0; li < wrapped.length; li++) {
        ctx.fillText(wrapped[li], innerX + 30, listY + li * titleLineH);
      }

      listY += blockH + itemGap;
      drawnMain++;
    }

    if (data.extraTitles.length > 0 && listY + 56 <= listMaxY) {
      ctx.strokeStyle = palette.divider;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(innerX, listY + 2);
      ctx.lineTo(innerX + innerW, listY + 2);
      ctx.stroke();

      listY += 18;
      ctx.font = makeFont(700, 19);
      ctx.fillStyle = palette.textMuted;
      ctx.fillText("EXTRA · 附加加练", innerX, listY);
      listY += 30;

      var extraFontSize = isSquare ? 24 : 27;
      var extraLineH = isSquare ? 34 : 38;
      ctx.font = makeFont(500, extraFontSize);
      ctx.fillStyle = palette.textSecondary;

      var extraJoined = data.extraTitles.join("  ·  ");
      var availableExtraLines = Math.max(1, Math.floor((listMaxY - listY) / extraLineH));
      var extraLines = wrapTextLines(
        ctx,
        extraJoined,
        innerW,
        Math.min(isSquare ? 1 : 2, availableExtraLines)
      );
      for (var ei = 0; ei < extraLines.length; ei++) {
        ctx.fillText(extraLines[ei], innerX, listY + ei * extraLineH);
      }
    }
    ctx.restore();

    cursorY += listPanelH + (isSquare ? 24 : 32);

    ctx.save();
    drawRoundedRect(ctx, padX, cursorY, contentW, musclePanelH, 28);
    ctx.fillStyle = palette.cardBg;
    ctx.fill();
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = palette.cardBorder;
    ctx.stroke();

    var figBoxW = isSquare ? 176 : 210;
    var figRect = {
      x: padX + 24,
      y: cursorY + 18,
      width: figBoxW,
      height: musclePanelH - 36
    };
    drawMuscleGraphic(ctx, figRect, data.muscles, palette, theme);

    var sepX = padX + figBoxW + 40;
    ctx.strokeStyle = palette.divider;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(sepX, cursorY + 28);
    ctx.lineTo(sepX, cursorY + musclePanelH - 28);
    ctx.stroke();

    var tagAreaX = sepX + 32;
    var tagAreaW = padX + contentW - 32 - tagAreaX;
    var tagY = cursorY + (isSquare ? 26 : 34);

    ctx.font = makeFont(700, 20);
    ctx.fillStyle = palette.textMuted;
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillText("TARGET MUSCLES · 目标肌群", tagAreaX, tagY);
    tagY += isSquare ? 38 : 46;

    var musclesToDraw = data.muscles.length > 0 ? data.muscles : ["全身激活"];
    var curTagX = tagAreaX;
    var tagH = isSquare ? 42 : 46;
    var tagGapX = 12;
    var tagGapY = 12;
    var tagMaxY = cursorY + musclePanelH - 24;

    for (var mi = 0; mi < musclesToDraw.length; mi++) {
      var mLabel = musclesToDraw[mi];
      ctx.font = makeFont(600, isSquare ? 22 : 24);
      var estW = Math.min(tagAreaW, ctx.measureText(mLabel).width + 40);

      if (curTagX + estW > tagAreaX + tagAreaW && curTagX > tagAreaX) {
        curTagX = tagAreaX;
        tagY += tagH + tagGapY;
      }

      if (tagY + tagH > tagMaxY) {
        break;
      }

      var pill = drawPill(ctx, curTagX, tagY, mLabel, {
        height: tagH,
        padX: 20,
        fontSize: isSquare ? 22 : 24,
        fontWeight: 600,
        maxWidth: tagAreaW,
        bg: mi < 2 ? palette.pillBg : palette.tagBg,
        border: mi < 2 ? palette.pillBorder : palette.tagBorder,
        color: mi < 2 ? palette.pillText : palette.tagText
      });
      curTagX += pill.width + tagGapX;
    }
    ctx.restore();

    var footerY = H - (isSquare ? 40 : 48);
    ctx.save();
    ctx.strokeStyle = palette.divider;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padX, footerY - 24);
    ctx.lineTo(W - padX, footerY - 24);
    ctx.stroke();

    ctx.font = makeFont(600, 22);
    ctx.fillStyle = palette.watermark;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText("DailyFit · dailyfit.cc", padX, footerY + 2);

    ctx.font = makeFont(500, 20);
    ctx.textAlign = "right";
    ctx.fillText(spec.width + "×" + spec.height, W - padX, footerY + 2);
    ctx.restore();

    return canvas;
  }

  function canvasToBlob(canvas) {
    return new Promise(function (resolve, reject) {
      if (canvas.toBlob) {
        canvas.toBlob(function (blob) {
          if (blob) {
            resolve(blob);
          } else {
            reject(new Error("Canvas 导出 PNG 失败"));
          }
        }, "image/png");
      } else {
        try {
          var dataUrl = canvas.toDataURL("image/png");
          var binary = atob(dataUrl.split(",")[1]);
          var arr = new Uint8Array(binary.length);
          for (var i = 0; i < binary.length; i++) {
            arr[i] = binary.charCodeAt(i);
          }
          resolve(new Blob([arr], { type: "image/png" }));
        } catch (err) {
          reject(err);
        }
      }
    });
  }

  function supportsFileShare() {
    if (
      typeof navigator === "undefined" ||
      typeof navigator.share !== "function" ||
      typeof navigator.canShare !== "function" ||
      typeof File === "undefined"
    ) {
      return false;
    }
    try {
      var probe = new File([new Uint8Array([0])], "probe.png", {
        type: "image/png"
      });
      return navigator.canShare({ files: [probe] }) === true;
    } catch (_err) {
      return false;
    }
  }

  var activeModalCleanup = null;

  function openShareModal(payload) {
    if (typeof activeModalCleanup === "function") {
      activeModalCleanup();
    }

    var data = normalizePayload(payload);
    var state = {
      aspect: "3:4",
      theme: data.theme,
      showNickname: Boolean(data.nickname),
      showStreak: data.streakDays > 0
    };

    var filename = "dailyfit-" + sanitizeDateForFilename(data.date) + ".png";
    var canSystemShare = supportsFileShare();
    var prevOverflow = document.body.style.overflow;

    var backdrop = document.createElement("div");
    backdrop.className = "df-share-backdrop";
    backdrop.setAttribute("role", "dialog");
    backdrop.setAttribute("aria-modal", "true");
    backdrop.setAttribute("aria-label", "生成训练分享图");
    backdrop.setAttribute("data-ui-theme", detectPageTheme());

    var modal = document.createElement("div");
    modal.className = "df-share-modal";

    var header = document.createElement("div");
    header.className = "df-share-header";

    var titleGroup = document.createElement("div");
    titleGroup.className = "df-share-title-group";
    var titleEl = document.createElement("h2");
    titleEl.className = "df-share-title";
    titleEl.textContent = "训练完成分享图";
    var subtitleEl = document.createElement("p");
    subtitleEl.className = "df-share-subtitle";
    subtitleEl.textContent = data.date + (data.weekday ? " · " + data.weekday : "");
    titleGroup.appendChild(titleEl);
    titleGroup.appendChild(subtitleEl);

    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "df-share-close";
    closeBtn.setAttribute("aria-label", "关闭分享弹窗");
    closeBtn.textContent = "×";

    header.appendChild(titleGroup);
    header.appendChild(closeBtn);

    var body = document.createElement("div");
    body.className = "df-share-body";

    var previewStage = document.createElement("div");
    previewStage.className = "df-share-preview-stage";

    var canvasWrap = document.createElement("div");
    canvasWrap.className = "df-share-canvas-wrap";

    var previewCanvas = document.createElement("canvas");
    previewCanvas.className = "df-share-preview-canvas";
    canvasWrap.appendChild(previewCanvas);

    var dimTag = document.createElement("div");
    dimTag.className = "df-share-dimension-tag";

    previewStage.appendChild(canvasWrap);
    previewStage.appendChild(dimTag);

    var controls = document.createElement("div");
    controls.className = "df-share-controls";

    var controlStack = document.createElement("div");
    controlStack.className = "df-share-control-stack";

    var aspectField = document.createElement("div");
    aspectField.className = "df-share-field";
    var aspectLabel = document.createElement("span");
    aspectLabel.className = "df-share-label";
    aspectLabel.textContent = "画幅比例";
    var aspectSeg = document.createElement("div");
    aspectSeg.className = "df-share-segmented";

    var aspectButtons = {};
    ["3:4", "1:1"].forEach(function (ratio) {
      var spec = ASPECT_SPECS[ratio];
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "df-share-seg-btn";
      btn.dataset.aspect = ratio;
      btn.innerHTML =
        "<span>" + spec.label + "</span><small>" + spec.hint + "</small>";
      btn.addEventListener("click", function () {
        if (state.aspect === ratio) return;
        state.aspect = ratio;
        syncControlsAndRender();
      });
      aspectButtons[ratio] = btn;
      aspectSeg.appendChild(btn);
    });
    aspectField.appendChild(aspectLabel);
    aspectField.appendChild(aspectSeg);

    var themeField = document.createElement("div");
    themeField.className = "df-share-field";
    var themeLabel = document.createElement("span");
    themeLabel.className = "df-share-label";
    themeLabel.textContent = "卡片主题";
    var themeSeg = document.createElement("div");
    themeSeg.className = "df-share-segmented";

    var themeButtons = {};
    [
      { key: "dark", label: "深色", hint: "暗黑杂志" },
      { key: "light", label: "浅色", hint: "极简清爽" }
    ].forEach(function (item) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "df-share-seg-btn";
      btn.dataset.theme = item.key;
      btn.innerHTML =
        "<span>" + item.label + "</span><small>" + item.hint + "</small>";
      btn.addEventListener("click", function () {
        if (state.theme === item.key) return;
        state.theme = item.key;
        syncControlsAndRender();
      });
      themeButtons[item.key] = btn;
      themeSeg.appendChild(btn);
    });
    themeField.appendChild(themeLabel);
    themeField.appendChild(themeSeg);

    var privacyField = document.createElement("div");
    privacyField.className = "df-share-field";
    var privacyLabel = document.createElement("span");
    privacyLabel.className = "df-share-label";
    privacyLabel.textContent = "隐私显示";

    var toggleList = document.createElement("div");
    toggleList.className = "df-share-toggle-list";

    function createToggle(labelText, hintText, checked, disabled, onChange) {
      var row = document.createElement("label");
      row.className = "df-share-toggle-item" + (disabled ? " is-disabled" : "");
      var meta = document.createElement("span");
      meta.className = "df-share-toggle-meta";
      var mainSpan = document.createElement("span");
      mainSpan.textContent = labelText;
      var hintSpan = document.createElement("span");
      hintSpan.className = "df-share-toggle-hint";
      hintSpan.textContent = hintText;
      meta.appendChild(mainSpan);
      meta.appendChild(hintSpan);

      var input = document.createElement("input");
      input.type = "checkbox";
      input.className = "df-share-checkbox";
      input.checked = checked;
      input.disabled = disabled;
      input.addEventListener("change", function () {
        onChange(input.checked);
      });

      row.appendChild(meta);
      row.appendChild(input);
      return { row: row, input: input };
    }

    var nickToggle = createToggle(
      payload?.avatarSrc ? "显示头像和昵称" : "显示昵称",
      data.nickname ? "@" + data.nickname : "未设置昵称",
      state.showNickname,
      !data.nickname,
      function (checked) {
        state.showNickname = checked;
        syncControlsAndRender();
      }
    );

    var streakToggle = createToggle(
      "显示连续打卡天数",
      data.streakDays > 0 ? "连续 " + data.streakDays + " 天" : "暂无连续记录",
      state.showStreak,
      data.streakDays <= 0,
      function (checked) {
        state.showStreak = checked;
        syncControlsAndRender();
      }
    );

    toggleList.appendChild(nickToggle.row);
    toggleList.appendChild(streakToggle.row);
    privacyField.appendChild(privacyLabel);
    privacyField.appendChild(toggleList);

    controlStack.appendChild(aspectField);
    controlStack.appendChild(themeField);
    controlStack.appendChild(privacyField);

    var actions = document.createElement("div");
    actions.className = "df-share-actions";

    var btnRow = document.createElement("div");
    btnRow.className = "df-share-btn-row";

    var saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "df-share-btn df-share-btn--primary";
    saveBtn.textContent = "保存 PNG";

    var copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "df-share-btn";
    copyBtn.textContent = "复制图片";

    btnRow.appendChild(saveBtn);
    btnRow.appendChild(copyBtn);
    actions.appendChild(btnRow);

    var shareBtn = null;
    if (canSystemShare) {
      shareBtn = document.createElement("button");
      shareBtn.type = "button";
      shareBtn.className = "df-share-btn df-share-btn--full";
      shareBtn.textContent = "系统分享";
      actions.appendChild(shareBtn);
    }

    var statusEl = document.createElement("div");
    statusEl.className = "df-share-status";
    statusEl.setAttribute("aria-live", "polite");
    actions.appendChild(statusEl);

    controls.appendChild(controlStack);
    controls.appendChild(actions);

    body.appendChild(previewStage);
    body.appendChild(controls);

    modal.appendChild(header);
    modal.appendChild(body);
    backdrop.appendChild(modal);

    function setStatus(message, kind) {
      statusEl.textContent = message || "";
      if (kind) {
        statusEl.setAttribute("data-state", kind);
      } else {
        statusEl.removeAttribute("data-state");
      }
    }

    function syncControlsAndRender() {
      Object.keys(aspectButtons).forEach(function (k) {
        aspectButtons[k].classList.toggle("is-active", state.aspect === k);
      });
      Object.keys(themeButtons).forEach(function (k) {
        themeButtons[k].classList.toggle("is-active", state.theme === k);
      });

      renderShareCanvas(data, {
        canvas: previewCanvas,
        avatar: avatar,
        aspect: state.aspect,
        theme: state.theme,
        showNickname: state.showNickname,
        showStreak: state.showStreak
      });

      var spec = ASPECT_SPECS[state.aspect];
      dimTag.textContent = spec.width + " × " + spec.height + " px · PNG";
    }

    saveBtn.addEventListener("click", function () {
      saveBtn.disabled = true;
      canvasToBlob(previewCanvas)
        .then(function (blob) {
          var url = URL.createObjectURL(blob);
          var link = document.createElement("a");
          link.href = url;
          link.download = filename;
          document.body.appendChild(link);
          link.click();
          document.body.removeChild(link);
          setTimeout(function () {
            URL.revokeObjectURL(url);
          }, 1500);
          setStatus("已保存 " + filename, "success");
        })
        .catch(function () {
          setStatus("保存失败，请右键或长按预览图保存", "error");
        })
        .finally(function () {
          saveBtn.disabled = false;
        });
    });

    copyBtn.addEventListener("click", function () {
      var hasClipboardApi =
        typeof navigator !== "undefined" &&
        navigator.clipboard &&
        typeof navigator.clipboard.write === "function" &&
        typeof global.ClipboardItem === "function";

      if (!hasClipboardApi) {
        setStatus("当前浏览器不支持复制图片，请点击「保存 PNG」或长按图片", "warn");
        return;
      }

      copyBtn.disabled = true;
      canvasToBlob(previewCanvas)
        .then(function (blob) {
          var item = new global.ClipboardItem({ "image/png": blob });
          return navigator.clipboard.write([item]);
        })
        .then(function () {
          setStatus("图片已复制到剪贴板", "success");
        })
        .catch(function () {
          setStatus("剪贴板权限受限或环境不支持，请使用「保存 PNG」", "warn");
        })
        .finally(function () {
          copyBtn.disabled = false;
        });
    });

    if (shareBtn) {
      shareBtn.addEventListener("click", function () {
        shareBtn.disabled = true;
        canvasToBlob(previewCanvas)
          .then(function (blob) {
            var file = new File([blob], filename, { type: "image/png" });
            if (!navigator.canShare({ files: [file] })) {
              throw new Error("UNSUPPORTED");
            }
            return navigator.share({
              files: [file],
              title: "DailyFit 训练打卡 · " + data.date,
              text: "今日完成训练 " + data.totalMinutes + " 分钟"
            });
          })
          .then(function () {
            setStatus("已调起系统分享", "success");
          })
          .catch(function (err) {
            if (err && err.name === "AbortError") {
              setStatus("", null);
            } else {
              setStatus("系统分享暂不可用，请点击「保存 PNG」", "warn");
            }
          })
          .finally(function () {
            shareBtn.disabled = false;
          });
      });
    }

    function close() {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = prevOverflow;
      backdrop.classList.remove("is-open");
      setTimeout(function () {
        if (backdrop.parentNode) {
          backdrop.parentNode.removeChild(backdrop);
        }
      }, 180);
      if (activeModalCleanup === close) {
        activeModalCleanup = null;
      }
    }

    function onKeyDown(evt) {
      if (evt.key === "Escape") {
        evt.preventDefault();
        close();
      }
    }

    closeBtn.addEventListener("click", close);
    backdrop.addEventListener("click", function (evt) {
      if (evt.target === backdrop) {
        close();
      }
    });
    document.addEventListener("keydown", onKeyDown);

    var avatar = null;
    if (data.nickname && payload?.avatarSrc) {
      var picture = new Image();
      var exportButtons = [saveBtn, copyBtn, shareBtn].filter(Boolean);
      exportButtons.forEach(function (button) { button.disabled = true; });
      picture.onload = picture.onerror = function () {
        if (!backdrop.parentNode) return;
        if (picture.naturalWidth) avatar = picture;
        exportButtons.forEach(function (button) { button.disabled = false; });
        syncControlsAndRender();
      };
      picture.src = payload.avatarSrc;
    }
    document.body.appendChild(backdrop);
    document.body.style.overflow = "hidden";
    syncControlsAndRender();

    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(function () {
        if (backdrop.parentNode) {
          syncControlsAndRender();
        }
      });
    }

    requestAnimationFrame(function () {
      backdrop.classList.add("is-open");
    });

    activeModalCleanup = close;

    return {
      close: close,
      getCanvas: function () {
        return previewCanvas;
      },
      rerender: syncControlsAndRender
    };
  }

  global.DailyFitShare = {
    openShareModal: openShareModal,
    renderShareCanvas: renderShareCanvas
  };
})(typeof window !== "undefined" ? window : globalThis);
