/* DailyFit Share Card Generator — Editorial Poster & Photo Overlay Edition
 * Zero external dependencies, pure HTML5 Canvas 2D + Vanilla JS IIFE.
 * Exports: window.DailyFitShare = { openShareModal, renderShareCanvas }
 */
(function (global) {
  'use strict';

  function t(key, vars, fallback) {
    var i18n = global.DailyFitI18n;
    if (i18n && typeof i18n.t === 'function') {
      var out = i18n.t(key, vars);
      if (out !== key) return out;
    }
    return fallback != null ? fallback : key;
  }

  function isEn() {
    var i18n = global.DailyFitI18n;
    return Boolean(i18n && typeof i18n.getLang === 'function' && i18n.getLang() !== 'zh');
  }

  var FONT_SANS =
    '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Microsoft YaHei", sans-serif';
  var FONT_DISPLAY =
    '"SF Pro Display", "DIN Alternate", "Helvetica Neue", -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif';
  var FONT_MONO =
    '"SF Mono", ui-monospace, "JetBrains Mono", Menlo, Consolas, monospace';

  var CURATED_BG_PRESETS = [
    { id: 'bg-01', label: '晨光居家', url: '/static/share-bgs/bg-01.jpg' },
    { id: 'bg-02', label: '壶铃暖阳', url: '/static/share-bgs/bg-02.jpg' },
    { id: 'bg-03', label: '朝日跑道', url: '/static/share-bgs/bg-03.jpg' },
    { id: 'bg-04', label: '力量角落', url: '/static/share-bgs/bg-04.jpg' },
    { id: 'bg-05', label: '杠铃光影', url: '/static/share-bgs/bg-05.jpg' },
    { id: 'bg-06', label: '清晨伸展', url: '/static/share-bgs/bg-06.jpg' },
    { id: 'bg-07', label: '晨跑时刻', url: '/static/share-bgs/bg-07.jpg' },
    { id: 'bg-08', label: '哑铃力量', url: '/static/share-bgs/bg-08.jpg' },
    { id: 'bg-09', label: '练后补水', url: '/static/share-bgs/bg-09.jpg' },
    { id: 'bg-10', label: '户外单杠', url: '/static/share-bgs/bg-10.jpg' }
  ];

  var SLOGAN_POOLS = {
    streak: [
      { zh: '每一滴汗，都在重写明天的自己', en: 'EVERY DROP OF SWEAT REWRITES TOMORROW' },
      { zh: '把坚持变成呼吸，把自律过成日常', en: 'DISCIPLINE TURNED INTO DAILY RHYTHM' },
      { zh: '连续打卡不是数字，是日复一日的兑现', en: 'CONSISTENCY COMPOUNDS IN SILENCE' },
      { zh: '时间看得见你流过的每一滴汗', en: 'TIME HONORS EVERY SINGLE REP' }
    ],
    hiit: [
      { zh: '心跳加速的那一刻，才算真正活着', en: 'EARN THE HEARTBEAT · OWN THE DAY' },
      { zh: '燃尽疲惫，把多巴胺留给今天', en: 'BURN THROUGH NOISE · KEEP THE SPARK' },
      { zh: '高强度之后，是更轻盈的自己', en: 'PUSH HARDER · BREATHE FREER' },
      { zh: '汗水会干，但完成的那一刻永远闪光', en: 'SWEAT DRIES · PRIDE STAYS' }
    ],
    strength: [
      { zh: '雕刻线条，更雕刻不被打败的心态', en: 'BUILD STRENGTH · SHAPE RESILIENCE' },
      { zh: '每一次发力，都是向更强处生长', en: 'STRONGER WITH EVERY SINGLE SET' },
      { zh: '今天的酸痛，是明天更稳的底气', en: 'TODAY’S EFFORT IS TOMORROW’S POWER' }
    ],
    general: [
      { zh: '自律给你的，是随时出发的底气', en: 'SHOW UP · MOVE STRONG · STAY FREE' },
      { zh: '动起来的那一刻，今天就已经赢了', en: 'MOTION CHANGES EVERYTHING' },
      { zh: '不必等状态满分，完成本身就是答案', en: 'DONE BEATS PERFECT · EVERY TIME' },
      { zh: '给身体 30 分钟，换一整天的清醒', en: 'MOVE YOUR BODY · CLEAR YOUR MIND' },
      { zh: '与其焦虑明天，不如先挥洒今天的汗水', en: 'SWEAT OUT THE DOUBT · OWN TODAY' },
      { zh: '每一次打卡，都是对热爱的认真回应', en: 'SHOWING UP IS THE REAL VICTORY' }
    ]
  };

  var WEEKDAY_SHORT_ZH = ['一', '二', '三', '四', '五', '六', '日'];
  var WEEKDAY_SHORT_EN = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];
  var IMAGE_CACHE = Object.create(null);

  function getSloganPool(data) {
    var titleText = ((data && data.mainTitles ? data.mainTitles.join(' ') : '') + ' ' + (data && data.videoSubtitle || '')).toLowerCase();
    var streak = Number(data && data.streakDays) || 0;
    var pool = [];
    if (streak >= 7) pool = pool.concat(SLOGAN_POOLS.streak);
    if (/hiit|cardio|燃脂|有氧|跳绳|tabata|run/.test(titleText)) pool = pool.concat(SLOGAN_POOLS.hiit);
    if (/forge|strength|哑铃|力量|核心|core|upper|lower|leg|glute/.test(titleText)) pool = pool.concat(SLOGAN_POOLS.strength);
    pool = pool.concat(SLOGAN_POOLS.general);
    // Deduplicate
    var seen = Object.create(null);
    return pool.filter(function (item) {
      if (seen[item.zh]) return false;
      seen[item.zh] = true;
      return true;
    });
  }

  function pickDefaultSloganIndex(data, pool) {
    var seedStr = String((data && data.date) || '2026-01-01');
    var sum = 0;
    for (var i = 0; i < seedStr.length; i++) sum += seedStr.charCodeAt(i);
    return pool.length ? sum % pool.length : 0;
  }

  function pickRandomPresetIndex(excludeIndex) {
    var len = CURATED_BG_PRESETS.length;
    if (len <= 1) return 0;
    var idx = Math.floor(Math.random() * len);
    if (idx === excludeIndex) idx = (idx + 1 + Math.floor(Math.random() * (len - 1))) % len;
    return idx;
  }

  function loadImageCached(src) {
    return new Promise(function (resolve) {
      if (!src) return resolve(null);
      if (IMAGE_CACHE[src] && IMAGE_CACHE[src].complete && IMAGE_CACHE[src].naturalWidth > 0) {
        return resolve(IMAGE_CACHE[src]);
      }
      var img = new Image();
      if (!/^data:|^blob:/i.test(src)) {
        img.crossOrigin = 'anonymous';
      }
      img.onload = function () {
        if (!/^blob:/i.test(src)) IMAGE_CACHE[src] = img;
        resolve(img);
      };
      img.onerror = function () {
        resolve(null);
      };
      img.src = src;
    });
  }

  function roundRectPath(ctx, x, y, w, h, r) {
    var radius = Math.max(0, Math.min(r, w / 2, h / 2));
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + w, y, x + w, y + h, radius);
    ctx.arcTo(x + w, y + h, x, y + h, radius);
    ctx.arcTo(x, y + h, x, y, radius);
    ctx.arcTo(x, y, x + w, y, radius);
    ctx.closePath();
  }

  function drawCoverImage(ctx, img, x, y, w, h) {
    if (!img || !img.naturalWidth || !img.naturalHeight) return;
    var iw = img.naturalWidth;
    var ih = img.naturalHeight;
    var scale = Math.max(w / iw, h / ih);
    var dw = iw * scale;
    var dh = ih * scale;
    var dx = x + (w - dw) / 2;
    var dy = y + (h - dh) / 2;
    ctx.drawImage(img, dx, dy, dw, dh);
  }

  function truncateText(ctx, text, maxW) {
    var str = String(text || '');
    if (ctx.measureText(str).width <= maxW) return str;
    var ell = '…';
    var lo = 0;
    var hi = str.length;
    while (lo < hi) {
      var mid = Math.ceil((lo + hi) / 2);
      if (ctx.measureText(str.slice(0, mid) + ell).width <= maxW) lo = mid;
      else hi = mid - 1;
    }
    return str.slice(0, Math.max(1, lo)) + ell;
  }

  function wrapLines(ctx, text, maxW, maxLines) {
    var str = String(text || '').trim();
    if (!str) return [];
    var lines = [];
    var cur = '';
    for (var i = 0; i < str.length; i++) {
      var ch = str[i];
      if (ch === '\n') {
        lines.push(cur);
        cur = '';
        if (lines.length >= maxLines) return lines;
        continue;
      }
      var next = cur + ch;
      if (ctx.measureText(next).width > maxW && cur.length > 0) {
        lines.push(cur);
        cur = ch;
        if (lines.length >= maxLines) {
          lines[maxLines - 1] = truncateText(ctx, lines[maxLines - 1] + ch, maxW);
          return lines;
        }
      } else {
        cur = next;
      }
    }
    if (cur && lines.length < maxLines) lines.push(cur);
    return lines;
  }

  function drawPill(ctx, x, y, text, opts) {
    var o = opts || {};
    ctx.save();
    ctx.font = o.font || ('600 22px ' + FONT_SANS);
    var padX = o.padX != null ? o.padX : 20;
    var h = o.height || 44;
    var maxW = o.maxW || 600;
    var label = truncateText(ctx, text, maxW - padX * 2);
    var tw = ctx.measureText(label).width;
    var w = Math.min(maxW, tw + padX * 2);
    roundRectPath(ctx, x, y, w, h, h / 2);
    if (o.bg) {
      ctx.fillStyle = o.bg;
      ctx.fill();
    }
    if (o.border) {
      ctx.strokeStyle = o.border;
      ctx.lineWidth = o.borderWidth || 1.5;
      ctx.stroke();
    }
    ctx.fillStyle = o.color || '#ffffff';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText(label, x + padX, y + h / 2 + 1);
    ctx.restore();
    return w;
  }

  function getThemePalette(theme) {
    if (theme === 'light') {
      return {
        bgTop: '#f6f8f5',
        bgBottom: '#eaf1ee',
        accent: '#0f766e',
        accentBright: '#14b8a6',
        accentSoft: 'rgba(15, 118, 110, 0.11)',
        accentBorder: 'rgba(15, 118, 110, 0.28)',
        warm: '#c2410c',
        warmBg: 'rgba(234, 88, 12, 0.10)',
        warmBorder: 'rgba(234, 88, 12, 0.28)',
        ink: '#0f172a',
        inkSoft: '#334155',
        muted: '#64748b',
        cardBg: 'rgba(255, 255, 255, 0.88)',
        cardBorder: 'rgba(15, 23, 42, 0.09)',
        divider: 'rgba(15, 23, 42, 0.10)',
        barTrack: 'rgba(15, 23, 42, 0.08)',
        dotIdleBg: 'rgba(15, 23, 42, 0.06)',
        dotIdleText: '#64748b',
        dotDoneBg: 'rgba(15, 118, 110, 0.16)',
        dotDoneText: '#0f766e',
        dotTodayBg: '#0f766e',
        dotTodayText: '#ffffff'
      };
    }
    if (theme === 'photo') {
      return {
        bgTop: '#0b0f14',
        bgBottom: '#111820',
        accent: '#c6ff3d',
        accentBright: '#d9ff70',
        accentSoft: 'rgba(198, 255, 61, 0.16)',
        accentBorder: 'rgba(198, 255, 61, 0.42)',
        warm: '#fb923c',
        warmBg: 'rgba(251, 146, 60, 0.18)',
        warmBorder: 'rgba(251, 146, 60, 0.45)',
        ink: '#ffffff',
        inkSoft: 'rgba(255, 255, 255, 0.86)',
        muted: 'rgba(255, 255, 255, 0.64)',
        cardBg: 'rgba(12, 17, 23, 0.56)',
        cardBorder: 'rgba(255, 255, 255, 0.16)',
        divider: 'rgba(255, 255, 255, 0.15)',
        barTrack: 'rgba(255, 255, 255, 0.16)',
        dotIdleBg: 'rgba(255, 255, 255, 0.10)',
        dotIdleText: 'rgba(255, 255, 255, 0.62)',
        dotDoneBg: 'rgba(198, 255, 61, 0.22)',
        dotDoneText: '#c6ff3d',
        dotTodayBg: '#c6ff3d',
        dotTodayText: '#0b0f14'
      };
    }
    // dark
    return {
      bgTop: '#0b1015',
      bgBottom: '#101923',
      accent: '#c6ff3d',
      accentBright: '#d9ff70',
      accentSoft: 'rgba(198, 255, 61, 0.14)',
      accentBorder: 'rgba(198, 255, 61, 0.34)',
      warm: '#fb923c',
      warmBg: 'rgba(251, 146, 60, 0.14)',
      warmBorder: 'rgba(251, 146, 60, 0.36)',
      ink: '#f8fafc',
      inkSoft: '#cbd5e1',
      muted: '#8b9ab0',
      cardBg: 'rgba(255, 255, 255, 0.055)',
      cardBorder: 'rgba(255, 255, 255, 0.11)',
      divider: 'rgba(255, 255, 255, 0.10)',
      barTrack: 'rgba(255, 255, 255, 0.10)',
      dotIdleBg: 'rgba(255, 255, 255, 0.07)',
      dotIdleText: '#7c8ca3',
      dotDoneBg: 'rgba(198, 255, 61, 0.18)',
      dotDoneText: '#c6ff3d',
      dotTodayBg: '#c6ff3d',
      dotTodayText: '#0b1015'
    };
  }

  function drawBackground(ctx, W, H, theme, palette, bgImage, overlayStrength) {
    var grad = ctx.createLinearGradient(0, 0, W, H);
    grad.addColorStop(0, palette.bgTop);
    grad.addColorStop(1, palette.bgBottom);
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, W, H);

    if (theme === 'photo' && bgImage) {
      drawCoverImage(ctx, bgImage, 0, 0, W, H);
      var dim = Math.max(0.22, Math.min(0.88, Number(overlayStrength != null ? overlayStrength : 0.56)));
      // Cinematic top-to-bottom vignette so headline & lower cards stay ultra-legible while center photo breathes
      var sc = ctx.createLinearGradient(0, 0, 0, H);
      sc.addColorStop(0, 'rgba(8, 12, 17, ' + Math.min(0.92, dim + 0.14).toFixed(2) + ')');
      sc.addColorStop(0.34, 'rgba(8, 12, 17, ' + Math.max(0.16, dim - 0.16).toFixed(2) + ')');
      sc.addColorStop(0.62, 'rgba(8, 12, 17, ' + Math.min(0.88, dim + 0.04).toFixed(2) + ')');
      sc.addColorStop(1, 'rgba(8, 12, 17, ' + Math.min(0.94, dim + 0.22).toFixed(2) + ')');
      ctx.fillStyle = sc;
      ctx.fillRect(0, 0, W, H);
      return;
    }

    // Subtle atmospheric radial glows + editorial hairline grid for dark / light modes
    ctx.save();
    var glow1 = ctx.createRadialGradient(W * 0.85, H * 0.12, 20, W * 0.85, H * 0.12, W * 0.65);
    if (theme === 'light') {
      glow1.addColorStop(0, 'rgba(20, 184, 166, 0.15)');
      glow1.addColorStop(1, 'rgba(20, 184, 166, 0)');
    } else {
      glow1.addColorStop(0, 'rgba(198, 255, 61, 0.14)');
      glow1.addColorStop(1, 'rgba(198, 255, 61, 0)');
    }
    ctx.fillStyle = glow1;
    ctx.fillRect(0, 0, W, H);

    var glow2 = ctx.createRadialGradient(W * 0.14, H * 0.86, 20, W * 0.14, H * 0.86, W * 0.58);
    if (theme === 'light') {
      glow2.addColorStop(0, 'rgba(251, 146, 60, 0.10)');
      glow2.addColorStop(1, 'rgba(251, 146, 60, 0)');
    } else {
      glow2.addColorStop(0, 'rgba(56, 189, 248, 0.11)');
      glow2.addColorStop(1, 'rgba(56, 189, 248, 0)');
    }
    ctx.fillStyle = glow2;
    ctx.fillRect(0, 0, W, H);

    // Subtle geometric grid lines
    ctx.strokeStyle = theme === 'light' ? 'rgba(15, 23, 42, 0.032)' : 'rgba(255, 255, 255, 0.03)';
    ctx.lineWidth = 1;
    var step = 72;
    for (var gx = step; gx < W; gx += step) {
      ctx.beginPath();
      ctx.moveTo(gx, 0);
      ctx.lineTo(gx, H);
      ctx.stroke();
    }
    for (var gy = step; gy < H; gy += step) {
      ctx.beginPath();
      ctx.moveTo(0, gy);
      ctx.lineTo(W, gy);
      ctx.stroke();
    }
    ctx.restore();
  }

  function renderShareCanvas(canvas, rawData, opts) {
    if (!canvas) return;
    var data = rawData || {};
    var o = opts || {};
    var ratio = o.ratio === '1:1' ? '1:1' : '3:4';
    var theme = (o.theme === 'light' || o.theme === 'photo') ? o.theme : 'dark';
    var isSquare = ratio === '1:1';
    var W = 1080;
    var H = isSquare ? 1080 : 1440;

    if (canvas.width !== W || canvas.height !== H) {
      canvas.width = W;
      canvas.height = H;
    }

    var ctx = canvas.getContext('2d');
    if (!ctx) return;

    var showProfile = o.showProfile !== false;
    var showStreak = o.showStreak !== false;
    var showWeek = o.showWeek !== false;
    var showMuscles = o.showMuscles !== false;
    var overlayStrength = o.overlayStrength != null ? o.overlayStrength : 0.54;
    var bgImage = o.bgImage || null;
    var avatarImage = o.avatarImage || null;

    var en = isEn();
    var pool = getSloganPool(data);
    var defaultSlogan = pool[pickDefaultSloganIndex(data, pool)] || SLOGAN_POOLS.general[0];
    var sloganPrimary = (o.slogan && String(o.slogan).trim()) ? String(o.slogan).trim() : (en ? defaultSlogan.en : defaultSlogan.zh);
    var sloganSub = en ? 'DAILYFIT · SHOW UP STRONG' : (o.sloganEn || defaultSlogan.en);

    var P = getThemePalette(theme);
    drawBackground(ctx, W, H, theme, P, bgImage, overlayStrength);

    // Top accent hairline bar
    ctx.fillStyle = P.accent;
    ctx.fillRect(0, 0, W, 10);

    var padX = 68;
    var contentW = W - padX * 2;
    var cursorY = isSquare ? 56 : 72;

    // ------------------------------------------------------------------
    // 1. HEADER: Brand tag + Date + Streak badge
    // ------------------------------------------------------------------
    ctx.save();
    ctx.font = '700 22px ' + FONT_MONO;
    ctx.fillStyle = P.accent;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    ctx.fillText('DAILYFIT // WORKOUT LOG', padX, cursorY);

    var dateText = (data.date || '') + (data.weekday ? ' · ' + data.weekday : '');
    ctx.font = '700 ' + (isSquare ? '34px ' : '38px ') + FONT_DISPLAY;
    ctx.fillStyle = P.ink;
    ctx.fillText(dateText, padX, cursorY + 32);

    var streakDays = Number(data.streakDays) || 0;
    if (showStreak && streakDays > 0) {
      var streakText = t('share.streakBadge', { n: streakDays }, '🔥 连续打卡 ' + streakDays + ' 天');
      ctx.font = '700 23px ' + FONT_SANS;
      var sw = ctx.measureText(streakText).width + 40;
      drawPill(ctx, W - padX - sw, cursorY + 12, streakText, {
        font: '700 23px ' + FONT_SANS,
        height: 48,
        padX: 20,
        bg: P.warmBg,
        border: P.warmBorder,
        color: P.warm
      });
    } else if (data.totalPracticeDays > 0 && showStreak) {
      var totalText = t('share.totalDaysBadge', { n: data.totalPracticeDays }, '累计训练 ' + data.totalPracticeDays + ' 天');
      ctx.font = '700 22px ' + FONT_SANS;
      var tw = ctx.measureText(totalText).width + 38;
      drawPill(ctx, W - padX - tw, cursorY + 12, totalText, {
        font: '700 22px ' + FONT_SANS,
        height: 46,
        padX: 19,
        bg: P.accentSoft,
        border: P.accentBorder,
        color: P.accent
      });
    }
    ctx.restore();

    cursorY += isSquare ? 96 : 114;

    // ------------------------------------------------------------------
    // 2. EDITORIAL SLOGAN HERO (Inspiring display typography)
    // ------------------------------------------------------------------
    ctx.save();
    var sloganFontSize = en ? (isSquare ? 40 : 46) : (isSquare ? 48 : 56);
    ctx.font = '800 ' + sloganFontSize + 'px ' + FONT_SANS;
    var sloganLines = wrapLines(ctx, sloganPrimary, contentW - 28, 2);
    var lineH = Math.round(sloganFontSize * 1.24);
    var sloganBlockH = sloganLines.length * lineH + 28;

    // Left vertical accent bar
    roundRectPath(ctx, padX, cursorY + 6, 8, Math.max(54, sloganLines.length * lineH - 6), 4);
    ctx.fillStyle = P.accent;
    ctx.fill();

    ctx.fillStyle = P.ink;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    for (var sIdx = 0; sIdx < sloganLines.length; sIdx++) {
      ctx.fillText(sloganLines[sIdx], padX + 26, cursorY + sIdx * lineH);
    }

    ctx.font = '600 18px ' + FONT_MONO;
    ctx.fillStyle = P.muted;
    ctx.fillText(truncateText(ctx, sloganSub, contentW - 28), padX + 26, cursorY + sloganLines.length * lineH + 6);
    ctx.restore();

    cursorY += sloganBlockH + (isSquare ? 22 : 36);

    // For photo mode in 3:4, let the center photo breathe a bit if there's generous vertical room
    var footerH = isSquare ? 88 : 102;
    var muscleCardH = showMuscles ? (isSquare ? 218 : 262) : 0;
    var gapY = isSquare ? 18 : 24;

    // Compute exact workout session card height (never giant empty void!)
    var mains = Array.isArray(data.mainTitles) ? data.mainTitles.filter(Boolean) : [];
    var extras = Array.isArray(data.extraTitles) ? data.extraTitles.filter(Boolean) : [];
    var sessionItems = [];
    for (var mi = 0; mi < mains.length && sessionItems.length < 3; mi++) {
      sessionItems.push({ kind: 'main', text: mains[mi] });
    }
    for (var ei = 0; ei < extras.length && sessionItems.length < 3; ei++) {
      sessionItems.push({ kind: 'extra', text: extras[ei] });
    }
    if (!sessionItems.length) {
      sessionItems.push({ kind: 'main', text: t('share.defaultSession', null, '今日自律打卡完成') });
    }
    var hasSubtitle = Boolean(data.videoSubtitle && sessionItems.length === 1 && data.videoSubtitle !== sessionItems[0].text);
    var sessionRowH = isSquare ? 42 : 48;
    var sessionContentH = 62 + sessionItems.length * sessionRowH + (hasSubtitle ? 26 : 0) + (showWeek ? (isSquare ? 78 : 88) : 14);
    var metricCardH = isSquare ? 182 : 216;

    // Stack lower editorial cards cleanly anchored toward the bottom on 3:4 photo mode so the sunlit scene shines in the upper-middle!
    var totalCardsH = metricCardH + gapY + sessionContentH + (showMuscles ? gapY + muscleCardH : 0);
    var bottomAnchorY = H - footerH - (isSquare ? 18 : 26);
    var cardsStartY = cursorY;
    if (theme === 'photo' && !isSquare && (bottomAnchorY - totalCardsH) > cursorY + 24) {
      // Shift cards gently down to create an editorial breathing window over the sunlit photo
      cardsStartY = Math.min(bottomAnchorY - totalCardsH, cursorY + 128);
    } else if ((bottomAnchorY - totalCardsH) > cursorY + 20) {
      cardsStartY = cursorY + Math.round((bottomAnchorY - totalCardsH - cursorY) * 0.35);
    }

    // ------------------------------------------------------------------
    // 3. HERO METRIC CARD (Duration + Program Progress Bar + Session Count)
    // ------------------------------------------------------------------
    var cardY = cardsStartY;
    ctx.save();
    roundRectPath(ctx, padX, cardY, contentW, metricCardH, 28);
    ctx.fillStyle = P.cardBg;
    ctx.fill();
    ctx.strokeStyle = P.cardBorder;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Left: Big duration number
    var mins = Number(data.totalMinutes) || 0;
    var minStr = mins > 0 ? String(mins) : '--';
    ctx.font = '700 20px ' + FONT_MONO;
    ctx.fillStyle = P.muted;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    ctx.fillText(en ? 'TOTAL DURATION' : 'TOTAL DURATION · 训练时长', padX + 34, cardY + 26);

    var numFontSize = isSquare ? 96 : 114;
    ctx.font = '800 ' + numFontSize + 'px ' + FONT_DISPLAY;
    ctx.fillStyle = P.ink;
    ctx.textBaseline = 'alphabetic';
    var numBaseY = cardY + (isSquare ? 150 : 176);
    ctx.fillText(minStr, padX + 32, numBaseY);
    var numW = ctx.measureText(minStr).width;

    ctx.font = '800 32px ' + FONT_DISPLAY;
    ctx.fillStyle = P.accent;
    ctx.fillText('MIN', padX + 44 + numW, numBaseY - 4);

    // Right: Program progress + visual progress bar + count pill
    var rightX = padX + Math.max(360, numW + 170);
    var rightW = padX + contentW - rightX - 34;

    if (data.progressLabel && rightW > 180) {
      ctx.font = '700 24px ' + FONT_SANS;
      ctx.fillStyle = P.ink;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'top';
      ctx.fillText(truncateText(ctx, data.progressLabel, rightW), rightX, cardY + 38);

      // Progress bar
      var pct = typeof data.percent === 'number' && isFinite(data.percent)
        ? Math.max(0, Math.min(100, data.percent))
        : (data.done && data.total ? Math.round((data.done / data.total) * 100) : 0);
      var barY = cardY + 80;
      var barH = 12;
      roundRectPath(ctx, rightX, barY, rightW, barH, 6);
      ctx.fillStyle = P.barTrack;
      ctx.fill();
      if (pct > 0) {
        roundRectPath(ctx, rightX, barY, Math.max(16, rightW * (pct / 100)), barH, 6);
        ctx.fillStyle = P.accent;
        ctx.fill();
      }

      var metaLine = en
        ? ((pct > 0 ? 'Progress ' + pct + '%' : 'In progress') + '  ·  ' + Math.max(1, mains.length) + ' main' + (extras.length ? ' + ' + extras.length + ' extra' : ''))
        : ((pct > 0 ? '本遍进度 ' + pct + '%' : '跟练进行中') + '  ·  主练 ' + Math.max(1, mains.length) + ' 项' + (extras.length ? ' + 加练 ' + extras.length : ''));
      ctx.font = '600 21px ' + FONT_SANS;
      ctx.fillStyle = P.muted;
      ctx.fillText(truncateText(ctx, metaLine, rightW), rightX, barY + 26);

      if (data.rpe > 0) {
        drawPill(ctx, rightX, barY + 62, (en ? 'RPE ' : '体感 RPE ') + data.rpe + '/5', {
          font: '600 19px ' + FONT_SANS,
          height: 36,
          padX: 16,
          bg: P.accentSoft,
          border: P.accentBorder,
          color: P.accent
        });
      }
    } else if (rightW > 140) {
      var summaryLabel = en
        ? (Math.max(1, mains.length) + ' main' + (extras.length ? ' · ' + extras.length + ' extra' : ''))
        : ('主练 ' + Math.max(1, mains.length) + ' 项' + (extras.length ? ' · 加练 ' + extras.length + ' 项' : ''));
      drawPill(ctx, padX + contentW - 34 - Math.min(rightW, 280), cardY + 42, summaryLabel, {
        font: '700 22px ' + FONT_SANS,
        height: 44,
        padX: 20,
        bg: P.accentSoft,
        border: P.accentBorder,
        color: P.accent
      });
    }
    ctx.restore();

    cardY += metricCardH + gapY;

    // ------------------------------------------------------------------
    // 4. COMPACT WORKOUT SESSIONS + 7-DAY WEEKLY RHYTHM CARD
    // ------------------------------------------------------------------
    ctx.save();
    roundRectPath(ctx, padX, cardY, contentW, sessionContentH, 28);
    ctx.fillStyle = P.cardBg;
    ctx.fill();
    ctx.strokeStyle = P.cardBorder;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    ctx.font = '700 20px ' + FONT_MONO;
    ctx.fillStyle = P.muted;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    ctx.fillText(en ? 'WORKOUT SESSIONS' : 'WORKOUT SESSIONS · 训练内容', padX + 34, cardY + 24);

    // Optional keywords pills on top right
    var kws = Array.isArray(data.keywords) ? data.keywords.filter(Boolean).slice(0, 2) : [];
    if (kws.length) {
      var kwRight = padX + contentW - 34;
      for (var ki = kws.length - 1; ki >= 0; ki--) {
        ctx.font = '600 19px ' + FONT_SANS;
        var kwW = Math.min(180, ctx.measureText(kws[ki]).width + 28);
        kwRight -= kwW;
        drawPill(ctx, kwRight, cardY + 18, kws[ki], {
          font: '600 19px ' + FONT_SANS,
          height: 34,
          padX: 14,
          bg: P.accentSoft,
          color: P.accent
        });
        kwRight -= 10;
      }
    }

    var itemY = cardY + 62;
    for (var si = 0; si < sessionItems.length; si++) {
      var it = sessionItems[si];
      // Accent dot
      ctx.beginPath();
      ctx.arc(padX + 42, itemY + 18, 6, 0, Math.PI * 2);
      ctx.fillStyle = it.kind === 'extra' ? '#38bdf8' : P.accent;
      ctx.fill();

      ctx.font = '700 ' + (isSquare ? '28px ' : '30px ') + FONT_SANS;
      ctx.fillStyle = P.ink;
      ctx.textBaseline = 'top';
      var prefix = it.kind === 'extra' ? (en ? 'Extra · ' : '加练 · ') : '';
      ctx.fillText(truncateText(ctx, prefix + it.text, contentW - 96), padX + 62, itemY + 1);
      itemY += sessionRowH;
    }

    if (hasSubtitle) {
      ctx.font = '500 20px ' + FONT_SANS;
      ctx.fillStyle = P.muted;
      ctx.fillText(truncateText(ctx, data.videoSubtitle, contentW - 96), padX + 62, itemY - 6);
      itemY += 26;
    }

    // 7-Day Weekly Rhythm Strip inside the session card
    if (showWeek) {
      var divY = itemY + 10;
      ctx.strokeStyle = P.divider;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(padX + 34, divY);
      ctx.lineTo(padX + contentW - 34, divY);
      ctx.stroke();

      var weekY = divY + 20;
      ctx.font = '700 19px ' + FONT_MONO;
      ctx.fillStyle = P.muted;
      ctx.textBaseline = 'middle';
      ctx.fillText(en ? 'WEEKLY RHYTHM' : 'WEEKLY RHYTHM · 本周节奏', padX + 34, weekY + 20);

      var weekArr = Array.isArray(data.weekDays) && data.weekDays.length === 7
        ? data.weekDays
        : ['idle', 'idle', 'idle', 'idle', 'idle', 'idle', 'today'];

      var dotSize = 40;
      var dotGap = 12;
      var totalDotsW = 7 * dotSize + 6 * dotGap;
      var dotStartX = padX + contentW - 34 - totalDotsW;

      for (var wi = 0; wi < 7; wi++) {
        var dx = dotStartX + wi * (dotSize + dotGap);
        var st = weekArr[wi];
        roundRectPath(ctx, dx, weekY, dotSize, dotSize, 12);
        if (st === 'today') {
          ctx.fillStyle = P.dotTodayBg;
          ctx.fill();
          ctx.fillStyle = P.dotTodayText;
        } else if (st === 'done') {
          ctx.fillStyle = P.dotDoneBg;
          ctx.fill();
          ctx.strokeStyle = P.accentBorder;
          ctx.lineWidth = 1.2;
          ctx.stroke();
          ctx.fillStyle = P.dotDoneText;
        } else {
          ctx.fillStyle = P.dotIdleBg;
          ctx.fill();
          ctx.fillStyle = P.dotIdleText;
        }
        ctx.font = '700 19px ' + FONT_SANS;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText((en ? WEEKDAY_SHORT_EN : WEEKDAY_SHORT_ZH)[wi], dx + dotSize / 2, weekY + dotSize / 2 + 1);
      }
      ctx.textAlign = 'left';
    }
    ctx.restore();

    cardY += sessionContentH + gapY;

    // ------------------------------------------------------------------
    // 5. ANATOMICAL TARGET MUSCLES CARD (Dual-view Path2D figure)
    // ------------------------------------------------------------------
    if (showMuscles) {
      ctx.save();
      roundRectPath(ctx, padX, cardY, contentW, muscleCardH, 28);
      ctx.fillStyle = P.cardBg;
      ctx.fill();
      ctx.strokeStyle = P.cardBorder;
      ctx.lineWidth = 1.5;
      ctx.stroke();

      var figBoxW = isSquare ? 228 : 264;
      var figBoxH = muscleCardH - 36;
      var figX = padX + 24;
      var figY = cardY + 18;

      var viz = global.DailyFitViz;
      var muscleInput = (data.muscleWeights && Object.keys(data.muscleWeights).length)
        ? data.muscleWeights
        : (data.muscles || []);
      if (viz && typeof viz.drawMuscleCanvas === 'function') {
        viz.drawMuscleCanvas(ctx, {
          x: figX,
          y: figY,
          width: figBoxW,
          height: figBoxH,
          muscles: muscleInput,
          theme: theme,
          showLabels: !isSquare,
          fullBodyFallback: true
        });
      }

      // Vertical separator
      var sepX = figX + figBoxW + 20;
      ctx.strokeStyle = P.divider;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(sepX, cardY + 30);
      ctx.lineTo(sepX, cardY + muscleCardH - 30);
      ctx.stroke();

      // Right side: Target muscles label + tags
      var mTextX = sepX + 30;
      var mMaxW = padX + contentW - mTextX - 30;
      ctx.font = '700 20px ' + FONT_MONO;
      ctx.fillStyle = P.muted;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'top';
      ctx.fillText(en ? 'TARGET MUSCLES' : 'TARGET MUSCLES · 目标肌群', mTextX, cardY + 30);

      var fullBodyLabel = t('share.fullBody', null, '全身激活');
      var mNames = Array.isArray(data.muscles) && data.muscles.length ? data.muscles : [fullBodyLabel];
      var pillX = mTextX;
      var pillY = cardY + 74;
      var pillH = 44;
      for (var pi = 0; pi < mNames.length && pi < 8; pi++) {
        ctx.font = '700 22px ' + FONT_SANS;
        var pw = Math.min(mMaxW, ctx.measureText(mNames[pi]).width + 36);
        if (pillX + pw > mTextX + mMaxW && pillX > mTextX) {
          pillX = mTextX;
          pillY += pillH + 12;
        }
        if (pillY + pillH > cardY + muscleCardH - 18) break;
        drawPill(ctx, pillX, pillY, mNames[pi], {
          font: '700 22px ' + FONT_SANS,
          height: pillH,
          padX: 18,
          bg: P.accentSoft,
          border: P.accentBorder,
          color: P.accent
        });
        pillX += pw + 12;
      }

      if (mNames.length === 1 && mNames[0] === fullBodyLabel) {
        ctx.font = '500 20px ' + FONT_SANS;
        ctx.fillStyle = P.muted;
        ctx.fillText(t('share.fullBodyDesc', null, '全身综合激活 · 保持核心稳定与呼吸节奏'), mTextX, pillY + pillH + 18);
      }
      ctx.restore();
    }

    // ------------------------------------------------------------------
    // 6. FOOTER: Avatar + Nickname + Brand Mark
    // ------------------------------------------------------------------
    var footY = H - footerH;
    ctx.save();
    ctx.strokeStyle = P.divider;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padX, footY + 8);
    ctx.lineTo(W - padX, footY + 8);
    ctx.stroke();

    var centerY = footY + 8 + (footerH - 8) / 2;
    var leftTextX = padX;

    if (showProfile && data.nickname) {
      var avR = 24;
      var avCx = padX + avR;
      if (avatarImage) {
        ctx.save();
        ctx.beginPath();
        ctx.arc(avCx, centerY, avR, 0, Math.PI * 2);
        ctx.clip();
        drawCoverImage(ctx, avatarImage, avCx - avR, centerY - avR, avR * 2, avR * 2);
        ctx.restore();
        ctx.beginPath();
        ctx.arc(avCx, centerY, avR, 0, Math.PI * 2);
        ctx.strokeStyle = P.accentBorder;
        ctx.lineWidth = 2;
        ctx.stroke();
        leftTextX = avCx + avR + 16;
      }
      ctx.font = '700 24px ' + FONT_SANS;
      ctx.fillStyle = P.inkSoft;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText('@' + truncateText(ctx, data.nickname, 340), leftTextX, centerY + 1);
    } else {
      ctx.font = '700 22px ' + FONT_MONO;
      ctx.fillStyle = P.inkSoft;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText('DAILYFIT · KEEP MOVING', padX, centerY + 1);
    }

    ctx.font = '600 21px ' + FONT_MONO;
    ctx.fillStyle = P.muted;
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    ctx.fillText('dailyfit.cc', W - padX, centerY + 1);
    ctx.restore();
  }

  function escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function showToastFallback(msg) {
    var t = document.getElementById('toast');
    if (t) {
      t.textContent = msg;
      t.classList.add('show');
      clearTimeout(t._shareTimer);
      t._shareTimer = setTimeout(function () {
        t.classList.remove('show');
      }, 2600);
    }
  }

  function openShareModal(payload) {
    var data = payload || {};
    var existing = document.getElementById('df-share-overlay');
    if (existing) existing.remove();

    var pool = getSloganPool(data);
    var sloganIdx = pickDefaultSloganIndex(data, pool);
    var initialPresetIdx = pickRandomPresetIndex(-1);

    var en = isEn();
    var state = {
      ratio: '3:4',
      theme: 'photo',
      presetIdx: initialPresetIdx,
      customBgUrl: null,
      customBgImage: null,
      presetBgImage: null,
      avatarImage: null,
      overlayStrength: 0.52,
      slogan: en ? pool[sloganIdx].en : pool[sloganIdx].zh,
      sloganEn: pool[sloganIdx].en,
      showProfile: Boolean(data.nickname),
      showStreak: true,
      showWeek: true,
      showMuscles: true,
      renderSeq: 0
    };

    var overlay = document.createElement('div');
    overlay.id = 'df-share-overlay';
    overlay.className = 'dfs-overlay';
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-label', t('share.modalAria', null, '生成运动打卡海报'));

    var presetsHtml = CURATED_BG_PRESETS.map(function (p, i) {
      var pLabel = en ? ('Scene ' + (i + 1)) : p.label;
      return (
        '<button type="button" class="dfs-bg-thumb' + (i === state.presetIdx ? ' is-active' : '') + '"' +
        ' data-bg-idx="' + i + '" aria-label="' + escapeHtml(pLabel) + '" title="' + escapeHtml(pLabel) + '">' +
          '<img src="' + escapeHtml(p.url) + '" alt="' + escapeHtml(pLabel) + '" loading="lazy" />' +
          '<span>' + escapeHtml(pLabel) + '</span>' +
        '</button>'
      );
    }).join('');

    var canNativeShare = Boolean(navigator.share && navigator.canShare);

    overlay.innerHTML =
      '<div class="dfs-modal">' +
        '<div class="dfs-sheet-handle" aria-hidden="true"><span></span></div>' +
        '<div class="dfs-header">' +
          '<div class="dfs-header-title">' +
            '<h2>' + escapeHtml(t('share.title', null, '打卡海报')) + '</h2>' +
            '<span class="dfs-header-sub">' + escapeHtml(t('share.subtitle', null, '高清原图本地生成 · 支持小红书 / 朋友圈')) + '</span>' +
          '</div>' +
          '<button type="button" class="dfs-close" id="dfs-close" aria-label="' + escapeHtml(t('common.close', null, '关闭')) + '">✕</button>' +
        '</div>' +
        '<div class="dfs-body">' +
          '<div class="dfs-stage" id="dfs-stage">' +
            '<div class="dfs-canvas-wrap">' +
              '<canvas id="dfs-canvas"></canvas>' +
            '</div>' +
          '</div>' +
          '<div class="dfs-panel">' +
            '<div class="dfs-panel-scroll">' +
              '<div class="dfs-group">' +
                '<div class="dfs-label-row"><span class="dfs-label">' + escapeHtml(t('share.ratio', null, '画幅比例')) + '</span></div>' +
                '<div class="dfs-seg" role="group" aria-label="' + escapeHtml(t('share.ratio', null, '画幅比例')) + '">' +
                  '<button type="button" class="dfs-seg-btn is-active" data-ratio="3:4">' + escapeHtml(t('share.ratio34', null, '3:4 竖版')) + '<small>' + escapeHtml(t('share.ratio34Sub', null, '小红书')) + '</small></button>' +
                  '<button type="button" class="dfs-seg-btn" data-ratio="1:1">' + escapeHtml(t('share.ratio11', null, '1:1 方形')) + '<small>' + escapeHtml(t('share.ratio11Sub', null, '朋友圈')) + '</small></button>' +
                '</div>' +
              '</div>' +

              '<div class="dfs-group">' +
                '<div class="dfs-label-row"><span class="dfs-label">' + escapeHtml(t('share.style', null, '海报风格')) + '</span></div>' +
                '<div class="dfs-seg dfs-seg--3" role="group" aria-label="' + escapeHtml(t('share.style', null, '海报风格')) + '">' +
                  '<button type="button" class="dfs-seg-btn is-active" data-theme="photo">' + escapeHtml(t('share.stylePhoto', null, '照片叠图')) + '</button>' +
                  '<button type="button" class="dfs-seg-btn" data-theme="dark">' + escapeHtml(t('share.styleDark', null, '深邃暗夜')) + '</button>' +
                  '<button type="button" class="dfs-seg-btn" data-theme="light">' + escapeHtml(t('share.styleLight', null, '清晨浅雾')) + '</button>' +
                '</div>' +
              '</div>' +

              '<div class="dfs-group dfs-photo-box" id="dfs-photo-box">' +
                '<div class="dfs-label-row">' +
                  '<span class="dfs-label">' + escapeHtml(t('share.bgLabel', null, '背景图（10 张精选）')) + '</span>' +
                  '<div class="dfs-label-actions">' +
                    '<label class="dfs-mini-btn" id="dfs-bg-upload-label">' +
                      '<input type="file" id="dfs-photo-input" accept="image/*" hidden />' +
                      '<span>' + escapeHtml(t('share.uploadPhoto', null, '上传照片')) + '</span>' +
                    '</label>' +
                    '<button type="button" class="dfs-mini-btn" id="dfs-bg-random">' + escapeHtml(t('share.random', null, '随机')) + '</button>' +
                  '</div>' +
                '</div>' +
                '<div class="dfs-bg-strip" id="dfs-bg-strip">' +
                  presetsHtml +
                '</div>' +
                '<div class="dfs-custom-bar" id="dfs-custom-bar" hidden>' +
                  '<span class="dfs-custom-tag">' + escapeHtml(t('share.customTag', null, '✓ 正在使用本地照片（仅本地渲染，不上传服务器）')) + '</span>' +
                  '<button type="button" class="dfs-mini-btn" id="dfs-clear-custom">' + escapeHtml(t('share.backToPreset', null, '换回精选')) + '</button>' +
                '</div>' +
                '<div class="dfs-slider-row">' +
                  '<span class="dfs-slider-label">' + escapeHtml(t('share.dimmer', null, '遮罩深浅')) + '</span>' +
                  '<input type="range" id="dfs-dim-slider" min="25" max="85" step="1" value="' + Math.round(state.overlayStrength * 100) + '" />' +
                  '<span class="dfs-slider-val" id="dfs-dim-val">' + Math.round(state.overlayStrength * 100) + '%</span>' +
                '</div>' +
              '</div>' +

              '<div class="dfs-group">' +
                '<div class="dfs-label-row">' +
                  '<span class="dfs-label">' + escapeHtml(t('share.slogan', null, '鼓舞金句')) + '</span>' +
                  '<button type="button" class="dfs-mini-btn" id="dfs-slogan-next">' + escapeHtml(t('share.sloganNext', null, '换一句 ↻')) + '</button>' +
                '</div>' +
                '<input type="text" class="dfs-input" id="dfs-slogan-input" maxlength="64" value="' + escapeHtml(state.slogan) + '" placeholder="' + escapeHtml(t('share.sloganPh', null, '输入一句鼓励自己的话')) + '" />' +
              '</div>' +

              '<div class="dfs-group">' +
                '<div class="dfs-label-row"><span class="dfs-label">' + escapeHtml(t('share.elements', null, '显示元素')) + '</span></div>' +
                '<div class="dfs-chips">' +
                  '<button type="button" class="dfs-chip' + (state.showProfile ? ' is-on' : '') + '" data-toggle="showProfile">' + escapeHtml(t('share.elProfile', null, '头像昵称')) + '</button>' +
                  '<button type="button" class="dfs-chip' + (state.showStreak ? ' is-on' : '') + '" data-toggle="showStreak">' + escapeHtml(t('share.elStreak', null, '连续打卡')) + '</button>' +
                  '<button type="button" class="dfs-chip' + (state.showWeek ? ' is-on' : '') + '" data-toggle="showWeek">' + escapeHtml(t('share.elWeek', null, '本周节奏')) + '</button>' +
                  '<button type="button" class="dfs-chip' + (state.showMuscles ? ' is-on' : '') + '" data-toggle="showMuscles">' + escapeHtml(t('share.elMuscles', null, '目标肌群')) + '</button>' +
                '</div>' +
              '</div>' +
            '</div>' +

            '<div class="dfs-actions">' +
              '<button type="button" class="dfs-btn dfs-btn--primary" id="dfs-download">' + escapeHtml(t('share.download', null, '保存高清 PNG')) + '</button>' +
              '<button type="button" class="dfs-btn dfs-btn--ghost" id="dfs-copy">' + escapeHtml(t('share.copyImg', null, '复制图片')) + '</button>' +
              (canNativeShare ? '<button type="button" class="dfs-btn dfs-btn--ghost" id="dfs-native-share">' + escapeHtml(t('share.nativeShare', null, '分享')) + '</button>' : '') +
            '</div>' +
          '</div>' +
        '</div>' +
      '</div>';

    document.body.appendChild(overlay);
    var prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    var canvas = overlay.querySelector('#dfs-canvas');
    var photoBox = overlay.querySelector('#dfs-photo-box');
    var customBar = overlay.querySelector('#dfs-custom-bar');
    var uploadLabel = overlay.querySelector('#dfs-bg-upload-label');
    var dimSlider = overlay.querySelector('#dfs-dim-slider');
    var dimVal = overlay.querySelector('#dfs-dim-val');
    var sloganInput = overlay.querySelector('#dfs-slogan-input');

    function syncThumbHighlight() {
      var thumbs = overlay.querySelectorAll('[data-bg-idx]');
      for (var i = 0; i < thumbs.length; i++) {
        var idx = Number(thumbs[i].getAttribute('data-bg-idx'));
        thumbs[i].classList.toggle('is-active', !state.customBgImage && idx === state.presetIdx);
      }
      uploadLabel.classList.toggle('is-active', Boolean(state.customBgImage));
      customBar.hidden = !state.customBgImage;
    }

    function redraw() {
      var activeBg = state.customBgImage || state.presetBgImage;
      renderShareCanvas(canvas, data, {
        ratio: state.ratio,
        theme: state.theme,
        bgImage: activeBg,
        avatarImage: state.avatarImage,
        overlayStrength: state.overlayStrength,
        slogan: state.slogan,
        sloganEn: state.sloganEn,
        showProfile: state.showProfile,
        showStreak: state.showStreak,
        showWeek: state.showWeek,
        showMuscles: state.showMuscles
      });
    }

    function loadActivePreset() {
      var preset = CURATED_BG_PRESETS[state.presetIdx];
      if (!preset) return;
      var seq = ++state.renderSeq;
      loadImageCached(preset.url).then(function (img) {
        if (seq !== state.renderSeq) return;
        state.presetBgImage = img;
        redraw();
      });
    }

    // Initial async loads: avatar + random preset background
    if (data.avatarSrc) {
      loadImageCached(data.avatarSrc).then(function (img) {
        state.avatarImage = img;
        redraw();
      });
    }
    redraw();
    loadActivePreset();

    function cleanup() {
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = prevOverflow;
      if (state.customBgUrl) {
        try { URL.revokeObjectURL(state.customBgUrl); } catch (_) {}
        state.customBgUrl = null;
      }
      overlay.remove();
    }

    function onKeyDown(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        cleanup();
      }
    }

    document.addEventListener('keydown', onKeyDown);
    overlay.addEventListener('click', function (e) {
      if (e.target === overlay) cleanup();
    });
    overlay.querySelector('#dfs-close').addEventListener('click', cleanup);

    // Ratio toggle
    overlay.querySelectorAll('[data-ratio]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.ratio = btn.getAttribute('data-ratio');
        overlay.querySelectorAll('[data-ratio]').forEach(function (b) {
          b.classList.toggle('is-active', b === btn);
        });
        redraw();
      });
    });

    // Theme toggle
    overlay.querySelectorAll('[data-theme]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        state.theme = btn.getAttribute('data-theme');
        overlay.querySelectorAll('[data-theme]').forEach(function (b) {
          b.classList.toggle('is-active', b === btn);
        });
        photoBox.hidden = state.theme !== 'photo';
        if (state.theme === 'photo' && !state.customBgImage && !state.presetBgImage) {
          loadActivePreset();
        }
        redraw();
      });
    });

    // Curated preset selection
    overlay.querySelectorAll('[data-bg-idx]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var idx = Number(btn.getAttribute('data-bg-idx'));
        state.presetIdx = idx;
        state.customBgImage = null;
        if (state.theme !== 'photo') {
          state.theme = 'photo';
          overlay.querySelectorAll('[data-theme]').forEach(function (b) {
            b.classList.toggle('is-active', b.getAttribute('data-theme') === 'photo');
          });
          photoBox.hidden = false;
        }
        syncThumbHighlight();
        loadActivePreset();
      });
    });

    // Random shuffle button
    overlay.querySelector('#dfs-bg-random').addEventListener('click', function () {
      state.customBgImage = null;
      state.presetIdx = pickRandomPresetIndex(state.presetIdx);
      syncThumbHighlight();
      var activeBtn = overlay.querySelector('[data-bg-idx="' + state.presetIdx + '"]');
      if (activeBtn && typeof activeBtn.scrollIntoView === 'function') {
        activeBtn.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' });
      }
      loadActivePreset();
    });

    // Local photo upload
    overlay.querySelector('#dfs-photo-input').addEventListener('change', function (e) {
      var file = e.target.files && e.target.files[0];
      if (!file) return;
      if (state.customBgUrl) {
        try { URL.revokeObjectURL(state.customBgUrl); } catch (_) {}
      }
      var objUrl = URL.createObjectURL(file);
      state.customBgUrl = objUrl;
      loadImageCached(objUrl).then(function (img) {
        if (!img) {
          showToastFallback(t('share.photoFail', null, '无法读取这张照片，请换一张试试'));
          return;
        }
        state.customBgImage = img;
        state.theme = 'photo';
        overlay.querySelectorAll('[data-theme]').forEach(function (b) {
          b.classList.toggle('is-active', b.getAttribute('data-theme') === 'photo');
        });
        photoBox.hidden = false;
        syncThumbHighlight();
        redraw();
      });
      e.target.value = '';
    });

    overlay.querySelector('#dfs-clear-custom').addEventListener('click', function () {
      state.customBgImage = null;
      syncThumbHighlight();
      if (!state.presetBgImage) loadActivePreset();
      else redraw();
    });

    // Dimmer slider
    dimSlider.addEventListener('input', function () {
      var pct = Number(dimSlider.value) || 52;
      state.overlayStrength = pct / 100;
      dimVal.textContent = pct + '%';
      redraw();
    });

    // Slogan switch & edit
    overlay.querySelector('#dfs-slogan-next').addEventListener('click', function () {
      sloganIdx = (sloganIdx + 1) % pool.length;
      state.slogan = isEn() ? pool[sloganIdx].en : pool[sloganIdx].zh;
      state.sloganEn = pool[sloganIdx].en;
      sloganInput.value = state.slogan;
      redraw();
    });

    sloganInput.addEventListener('input', function () {
      state.slogan = sloganInput.value;
      redraw();
    });

    // Element toggles
    overlay.querySelectorAll('[data-toggle]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var key = btn.getAttribute('data-toggle');
        state[key] = !state[key];
        btn.classList.toggle('is-on', state[key]);
        redraw();
      });
    });

    // Export helpers
    function filename() {
      var ds = String(data.date || 'today').replace(/[^0-9-]/g, '') || 'today';
      return 'dailyfit-' + ds + (state.ratio === '1:1' ? '-sq' : '') + '.png';
    }

    function canvasToBlob(cb) {
      if (canvas.toBlob) {
        canvas.toBlob(function (blob) { cb(blob); }, 'image/png', 1.0);
      } else {
        cb(null);
      }
    }

    overlay.querySelector('#dfs-download').addEventListener('click', function () {
      try {
        var url = canvas.toDataURL('image/png');
        var a = document.createElement('a');
        a.href = url;
        a.download = filename();
        document.body.appendChild(a);
        a.click();
        a.remove();
        showToastFallback(t('share.savedToast', null, '高清打卡海报已保存'));
      } catch (err) {
        showToastFallback(t('share.exportFail', null, '导出失败，请重试'));
      }
    });

    overlay.querySelector('#dfs-copy').addEventListener('click', function () {
      if (!navigator.clipboard || typeof ClipboardItem === 'undefined') {
        showToastFallback(t('share.copyUnsupported', null, '当前浏览器不支持直接复制图片，请点“保存高清 PNG”'));
        return;
      }
      canvasToBlob(function (blob) {
        if (!blob) return showToastFallback(t('share.copyFail', null, '复制失败'));
        navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })])
          .then(function () { showToastFallback(t('share.copiedImg', null, '图片已复制到剪贴板')); })
          .catch(function () { showToastFallback(t('share.copyFail', null, '复制失败，请点“保存高清 PNG”')); });
      });
    });

    var nativeShareBtn = overlay.querySelector('#dfs-native-share');
    if (nativeShareBtn) {
      nativeShareBtn.addEventListener('click', function () {
        canvasToBlob(function (blob) {
          if (!blob) return showToastFallback(t('share.exportFail', null, '生成图片失败'));
          var file = new File([blob], filename(), { type: 'image/png' });
          if (navigator.canShare && navigator.canShare({ files: [file] })) {
            navigator.share({
              files: [file],
              title: 'DailyFit',
              text: state.slogan
            }).catch(function () {});
          } else {
            showToastFallback(t('share.shareUnsupported', null, '当前设备不支持系统分享，请点“保存高清 PNG”'));
          }
        });
      });
    }
  }

  global.DailyFitShare = {
    CURATED_BG_PRESETS: CURATED_BG_PRESETS,
    openShareModal: openShareModal,
    renderShareCanvas: renderShareCanvas
  };
})(typeof window !== 'undefined' ? window : globalThis);
