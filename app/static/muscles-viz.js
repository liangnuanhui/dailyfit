/* DailyFit Phase 1 — Independent Visualization Components
 * Zero external dependencies, pure native JS IIFE, mounted on window.DailyFitViz.
 * Exports: { MUSCLE_LABELS, renderMiniBodySvg, renderMuscleCard, renderHeatmapCard }
 */
(function (global) {
  'use strict';

  var MUSCLE_IDS = [
    'chest',
    'back',
    'shoulders',
    'arms',
    'core',
    'glutes',
    'quads',
    'hamstrings',
    'calves',
    'cardio'
  ];

  function t(key, vars, fallback) {
    var i18n = global.DailyFitI18n;
    if (i18n && typeof i18n.t === 'function') {
      var out = i18n.t(key, vars);
      if (out !== key) return out;
    }
    return fallback != null ? fallback : key;
  }

  function getLang() {
    var i18n = global.DailyFitI18n;
    return i18n && typeof i18n.getLang === 'function' ? i18n.getLang() : 'zh';
  }

  var MUSCLE_LABELS_FALLBACK = {
    chest: '胸部',
    back: '背部',
    shoulders: '肩部',
    arms: '手臂',
    core: '核心',
    glutes: '臀部',
    quads: '股四头',
    hamstrings: '腘绳肌',
    calves: '小腿',
    cardio: '心肺'
  };

  function muscleLabel(id) {
    return t('muscle.' + id, null, MUSCLE_LABELS_FALLBACK[id] || id);
  }

  var MUSCLE_LABELS = {};
  MUSCLE_IDS.forEach(function (id) {
    Object.defineProperty(MUSCLE_LABELS, id, {
      enumerable: true,
      get: function () { return muscleLabel(id); }
    });
  });

  var WEEKDAY_CN = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
  var WEEKDAY_EN = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  var MONTH_SHORT_EN = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  function escapeHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function isValidMuscle(id) {
    return Object.prototype.hasOwnProperty.call(MUSCLE_LABELS, id);
  }

  function clamp01(n) {
    if (typeof n !== 'number' || !isFinite(n)) return 0;
    if (n <= 0) return 0;
    if (n >= 1) return 1;
    return n;
  }

  function weightToLevel(weight) {
    var w = clamp01(weight);
    if (w <= 0) return 0;
    if (w <= 0.25) return 1;
    if (w <= 0.5) return 2;
    if (w <= 0.75) return 3;
    return 4;
  }

  function extractNumericMetric(obj, fallback) {
    if (!obj || typeof obj !== 'object') return fallback;
    var candidates = ['weight', 'ratio', 'score', 'intensity', 'volume', 'sets', 'sessions', 'count', 'minutes', 'value'];
    for (var i = 0; i < candidates.length; i++) {
      var v = obj[candidates[i]];
      if (typeof v === 'number' && isFinite(v)) return v;
    }
    return fallback;
  }

  function normalizeMuscleWeights(input) {
    var raw = {};
    var i, key, item, val;

    if (!input) return raw;

    if (Array.isArray(input)) {
      for (i = 0; i < input.length; i++) {
        item = input[i];
        if (typeof item === 'string') {
          if (isValidMuscle(item)) raw[item] = 1;
        } else if (item && typeof item === 'object') {
          key = item.muscle || item.id || item.key;
          if (isValidMuscle(key)) {
            val = extractNumericMetric(item, 1);
            raw[key] = val;
          }
        }
      }
    } else if (typeof input === 'object') {
      for (key in input) {
        if (!Object.prototype.hasOwnProperty.call(input, key)) continue;
        if (!isValidMuscle(key)) continue;
        item = input[key];
        if (typeof item === 'number') {
          raw[key] = item;
        } else if (item && typeof item === 'object') {
          raw[key] = extractNumericMetric(item, 1);
        } else if (item) {
          raw[key] = 1;
        }
      }
    }

    var maxVal = 0;
    for (key in raw) {
      if (Object.prototype.hasOwnProperty.call(raw, key) && raw[key] > maxVal) {
        maxVal = raw[key];
      }
    }

    var out = {};
    for (key in raw) {
      if (!Object.prototype.hasOwnProperty.call(raw, key)) continue;
      if (maxVal > 1) {
        out[key] = clamp01(raw[key] / maxVal);
      } else {
        out[key] = clamp01(raw[key]);
      }
    }
    return out;
  }

  function formatDateISO(d) {
    var y = d.getFullYear();
    var m = String(d.getMonth() + 1).padStart(2, '0');
    var day = String(d.getDate()).padStart(2, '0');
    return y + '-' + m + '-' + day;
  }

  function parseDateISO(str) {
    if (!str || typeof str !== 'string') return null;
    var match = /^(\d{4})-(\d{2})-(\d{2})/.exec(str.trim());
    if (!match) return null;
    var d = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
    return isNaN(d.getTime()) ? null : d;
  }

  // Draw one side in a 100 × 198 view, then mirror across the spine.
  var SILHOUETTE = 'M50 5 C43 5 40 10 41 17 Q39 16 41 22 L42 23 Q43 26 44 27 L43 32 Q40 35 30 37 Q21 39 21 52 Q17 59 17 67 C12 74 13 81 9 89 L5 94 L3 99 Q4 101 7 97 L6 104 L9 107 L12 104 L14 92 Q21 82 24 71 Q29 66 31 56 Q36 66 35 76 L34 83 Q29 96 29 109 Q29 117 32 131 L32 141 C28 153 33 165 34 179 L33 185 L28 191 Q27 194 30 194 L40 194 Q42 193 41 188 L40 180 C41 168 47 160 44 146 L44 137 Q48 127 49 110 L50 105';
  var HAND_LINES = 'M9 95 L7 98 M8 104 L9 100 M10 105 L11 101';
  var FRONT = {
    shoulders: 'M34 37 Q22 38 21 53 Q29 51 30 47 Z',
    chest: 'M49.5 42 Q43 39 34 40 Q32 47 29 50 C35 52 36 59 46 57 Q50 56 49.5 51 Z',
    arms: 'M29 51 Q21 52 20 59 L19 69 Q27 66 29 51 Z M30 54 Q30 64 23 69 Q28 60 30 54 Z M18 69 Q13 76 11 89 L14 90 Q21 80 23 70 Q20 73 17 80 Z',
    core: 'M49.5 58 Q44 58 41 60 L42 66 Q46 64 49.5 65 Z M49.5 66 Q45 65 42 67 L42 73 L49.5 72 Z M49.5 73 L42 74 L42 80 L49.5 81 Z M49.5 82 L42 81 Q44 93 49.5 98 Z M32 54 L40 59 L41 74 L36 68 Z M36 70 L41 76 L43 88 L35 82 Z',
    quads: 'M34 87 C28 103 29 117 34 131 Q31 113 36 99 Z M35 91 C39 103 45 111 38 131 C33 124 32 111 35 91 Z M37 92 L49 104 Q49 117 43 125 Q45 109 37 92 Z M44 117 Q46 138 40 134 Q39 130 44 117 Z',
    calves: 'M33 142 Q28 153 36 179 Q33 160 37 145 Z M39 145 L43 142 Q46 159 39 173 Z'
  };
  var BACK = {
    shoulders: 'M32 37 Q21 39 21 53 Q26 48 34 47 L38 43 Z',
    back: 'M45 28 L49.5 31 L49.5 69 C46 58 43 46 32 37 Q43 35 45 28 Z M31 48 L39 45 Q45 53 46 60 Q38 54 31 48 Z M30 50 C37 53 44 61 48 62 L45 79 Q32 66 30 50 Z M36 69 L44 79 L36 85 Z M49.5 68 L49.5 93 L43 88 Z',
    arms: 'M29 49 Q20 52 18 67 L23 60 L24 67 Q30 61 29 49 Z M18 68 Q12 79 11 90 L14 90 Q20 81 23 69 L17 78 Z',
    glutes: 'M35 85 Q43 90 49.5 96 L49.5 107 C44 114 34 110 30 104 Q31 92 35 85 Z',
    hamstrings: 'M30 106 Q36 113 39 112 L35 137 Q30 124 30 106 Z M40 112 Q44 113 49 109 L42 135 Q38 125 40 112 Z M48 116 L44 135 L43 129 Z',
    calves: 'M36 139 C31 143 29 156 34 161 Q38 157 37 149 Z M41 138 C38 146 35 164 42 163 Q47 155 41 138 Z M33 162 L37 159 L42 165 L38 180 Z'
  };

  function bodyView(rear, weights) {
    var groups = rear ? BACK : FRONT;
    var side = Object.keys(groups).map(function (muscle) {
      return buildMusclePathSvg({ muscle: muscle, d: groups[muscle] }, weights);
    }).join('');
    var details = HAND_LINES + (rear
      ? ' M42 22 Q45 26 50 26 M34 136 L41 143 M43 136 L37 144 M34 184 Q37 181 40 184'
      : ' M44 27 Q48 31 50 30 M44 29 L49 39 L34 37 M34 83 Q45 90 50 103 M35 134 Q38 131 41 136 L39 141 L36 141 Z M34 182 L40 185 M32 190 L30 193 M35 190 L34 194');
    var mirror = 'translate(100 0) scale(-1 1)';
    var lines = '<path class="dfv-anatomy-lines" d="' + details + '"/>';
    // Keep the centre seam open so the head and pelvis have no dividing line.
    var outline = '<path class="dfv-body-outline" d="' + SILHOUETTE + '"/>';
    return '<g class="dfv-body-' + (rear ? 'back' : 'front') + '" transform="translate(' + (rear ? 110 : 0) + ' 0)">' +
      outline + '<g transform="' + mirror + '">' + outline + '</g>' +
      side + lines + '<g transform="' + mirror + '">' + side + lines + '</g></g>';
  }

  function buildMusclePathSvg(item, weights) {
    var w = weights[item.muscle] || 0;
    var level = weightToLevel(w);
    var active = level > 0 ? 'true' : 'false';
    var label = muscleLabel(item.muscle);
    return (
      '<path class="dfv-muscle-path" data-muscle="' + item.muscle + '"' +
      ' data-level="' + level + '" data-active="' + active + '"' +
      ' data-weight="' + w.toFixed(2) + '"' +
      ' d="' + item.d + '">' +
      '<title>' + escapeHtml(label) + '</title></path>'
    );
  }

  function renderMiniBodySvg(muscles, opts) {
    var options = opts || {};
    var size = options.size === 'mini' ? 'mini' : 'full';
    var mode = (options.mode === 'recovery' || options.mode === 'untrained') ? options.mode : 'volume';
    var showLabels = typeof options.showLabels === 'boolean' ? options.showLabels : (size === 'full');
    var extraClass = options.className ? ' ' + escapeHtml(options.className) : '';
    var ariaLabel = options.title || t('viz.bodyAria', null, '肌群分布人体图');

    var weights = normalizeMuscleWeights(muscles);
    var cardioW = weights.cardio || 0;
    var cardioLevel = weightToLevel(cardioW);
    var cardioActive = cardioLevel > 0 ? 'true' : 'false';

    var viewBoxHeight = showLabels ? 212 : 198;

    return (
      '<svg class="dfv-body-svg dfv-body-svg--' + size + extraClass + '"' +
      ' viewBox="0 0 210 ' + viewBoxHeight + '"' +
      ' data-size="' + size + '" data-mode="' + mode + '"' +
      ' role="img" aria-label="' + escapeHtml(ariaLabel) + '"' +
      ' xmlns="http://www.w3.org/2000/svg">' +
        bodyView(false, weights) + bodyView(true, weights) +
        '<g class="dfv-cardio-group" transform="translate(31.5 6) scale(.7)" data-muscle="cardio" data-active="' + cardioActive + '">' +
          '<path class="dfv-muscle-path dfv-cardio-badge" data-muscle="cardio"' +
            ' data-level="' + cardioLevel + '" data-active="' + cardioActive + '"' +
            ' data-weight="' + cardioW.toFixed(2) + '"' +
            ' d="M93 20 A12 12 0 1 1 117 20 A12 12 0 1 1 93 20 Z">' +
            '<title>' + escapeHtml(muscleLabel('cardio')) + '</title>' +
          '</path>' +
          '<path class="dfv-cardio-pulse" d="M97 20 H101 L103.5 15 L106.5 25 L109 18.5 L110.5 20 H113" />' +
        '</g>' +
        (showLabels
          ? '<text class="dfv-body-view-label" x="50" y="207">' + escapeHtml(t('viz.front', null, '正面')) + '</text>' +
            '<text class="dfv-body-view-label" x="160" y="207">' + escapeHtml(t('viz.back', null, '背面')) + '</text>'
          : '') +
      '</svg>'
    );
  }

  function buildVolumeEntry(key, entry) {
    var sessions = typeof entry.sessions === 'number' ? entry.sessions : (typeof entry.count === 'number' ? entry.count : null);
    var sets = typeof entry.sets === 'number' ? entry.sets : null;
    var minutes = typeof entry.minutes === 'number' ? entry.minutes : null;
    var value = extractNumericMetric(entry, 0);
    var parts = [];
    if (sessions != null && sessions > 0) parts.push(t('viz.sessionsUnit', { n: sessions }, sessions + ' 节'));
    if (sets != null && sets > 0) parts.push(t('viz.setsUnit', { n: sets }, sets + ' 组'));
    if (minutes != null && minutes > 0) parts.push(t('viz.minUnit', { n: Math.round(minutes) }, Math.round(minutes) + ' 分钟'));
    if (!parts.length && value > 0) {
      parts.push(value <= 1 && value % 1 !== 0 ? Math.round(value * 100) + '%' : String(value));
    }
    return {
      muscle: key,
      value: value,
      label: parts.join(' · ') || t('viz.trained', null, '已练')
    };
  }

  function normalizeVolumeItems(raw) {
    var list = [];
    var i, key, entry;

    if (!raw) return list;

    if (Array.isArray(raw)) {
      for (i = 0; i < raw.length; i++) {
        entry = raw[i];
        if (typeof entry === 'string' && isValidMuscle(entry)) {
          list.push({ muscle: entry, value: 1, label: t('viz.trained', null, '已练') });
        } else if (entry && typeof entry === 'object') {
          key = entry.muscle || entry.id || entry.key;
          if (!isValidMuscle(key)) continue;
          list.push(buildVolumeEntry(key, entry));
        }
      }
    } else if (typeof raw === 'object') {
      for (key in raw) {
        if (!Object.prototype.hasOwnProperty.call(raw, key) || !isValidMuscle(key)) continue;
        entry = raw[key];
        if (typeof entry === 'number') {
          if (entry <= 0) continue;
          list.push({
            muscle: key,
            value: entry,
            label: t('viz.scoreUnit', { n: entry.toFixed(entry % 1 === 0 ? 0 : 1) }, entry.toFixed(entry % 1 === 0 ? 0 : 1) + ' 刺激分')
          });
        } else if (entry && typeof entry === 'object') {
          var built = buildVolumeEntry(key, entry);
          if (built.value > 0) list.push(built);
        }
      }
    }

    var maxVal = 0;
    for (i = 0; i < list.length; i++) {
      if (list[i].value > maxVal) maxVal = list[i].value;
    }
    for (i = 0; i < list.length; i++) {
      list[i].weight = maxVal > 0 ? clamp01(list[i].value / maxVal) : 0;
    }
    list.sort(function (a, b) {
      return b.value - a.value;
    });
    return list;
  }

  function buildStatusEntry(key, entry, mode) {
    var note = '';
    if (typeof entry.note === 'string' && entry.note) {
      note = entry.note;
    } else if (mode === 'recovery') {
      var hrs = typeof entry.hoursAgo === 'number' ? entry.hoursAgo
        : (typeof entry.hours_since === 'number' ? entry.hours_since
          : (typeof entry.hours_ago === 'number' ? entry.hours_ago : null));
      if (typeof entry.remaining_hours === 'number') {
        var rem = Math.max(1, Math.round(entry.remaining_hours));
        note = t('viz.recoverHours', { n: rem }, '约 ' + rem + 'h 恢复');
      } else if (hrs !== null) {
        note = hrs === 0 ? t('viz.trainedToday', null, '今日已练') : t('viz.hoursAgo', { n: Math.round(hrs) }, Math.round(hrs) + 'h 前训练');
      } else {
        note = t('viz.recovering', null, '恢复中');
      }
    } else {
      var days = typeof entry.daysSince === 'number' ? entry.daysSince
        : (typeof entry.days_since === 'number' ? entry.days_since
          : (typeof entry.days_ago === 'number' ? entry.days_ago : null));
      if (days !== null) {
        note = t('viz.daysUntrained', { n: Math.round(days) }, Math.round(days) + ' 天未练');
      } else if (entry.daysSince === null) {
        note = t('viz.neverTrained', null, '尚未练过');
      } else {
        note = t('viz.toWake', null, '待唤醒');
      }
    }
    var w = typeof entry.weight === 'number' ? clamp01(entry.weight) : 0.85;
    return { muscle: key, weight: w > 0 ? w : 0.85, note: note };
  }

  function normalizeStatusItems(raw, mode) {
    var list = [];
    var i, key, entry;

    if (!raw) return list;

    if (Array.isArray(raw)) {
      for (i = 0; i < raw.length; i++) {
        entry = raw[i];
        if (typeof entry === 'string' && isValidMuscle(entry)) {
          list.push({ muscle: entry, weight: 0.85, note: mode === 'recovery' ? t('viz.recovering', null, '恢复中') : t('viz.recentUntrained', null, '近期未练') });
        } else if (entry && typeof entry === 'object') {
          key = entry.muscle || entry.id || entry.key;
          if (!isValidMuscle(key)) continue;
          list.push(buildStatusEntry(key, entry, mode));
        }
      }
    } else if (typeof raw === 'object') {
      for (key in raw) {
        if (!Object.prototype.hasOwnProperty.call(raw, key) || !isValidMuscle(key)) continue;
        entry = raw[key];
        if (entry === false || entry === 0 || entry == null) continue;
        if (typeof entry === 'object') {
          list.push(buildStatusEntry(key, entry, mode));
        } else {
          list.push({
            muscle: key,
            weight: typeof entry === 'number' ? clamp01(entry > 1 ? 0.85 : entry) : 0.85,
            note: mode === 'recovery' ? t('viz.recovering', null, '恢复中') : (typeof entry === 'number' && entry > 1 ? t('viz.daysUntrained', { n: entry }, entry + ' 天未练') : t('viz.recentUntrained', null, '近期未练'))
          });
        }
      }
    }

    return list;
  }

  function extractMuscleTabsData(reviewMuscles) {
    var src = reviewMuscles || {};
    var raw7d = src['7d'] || src.volume7d || src.d7 || src.last_7d || src.window_7d || src.recent_7d || src.days_7 || src.week;
    var raw30d = src['30d'] || src.volume30d || src.d30 || src.last_30d || src.window_30d || src.recent_30d || src.days_30 || src.month;
    var rawRec = src.recovery || src.recovering || src.in_recovery;
    var rawUntrained = src.untrained || src.neglected || src.dormant || src.to_wake;

    var items7d = normalizeVolumeItems(raw7d);
    var items30d = normalizeVolumeItems(raw30d);
    var itemsRec = normalizeStatusItems(rawRec, 'recovery');
    var itemsUntrained = normalizeStatusItems(rawUntrained, 'untrained');

    if (!rawUntrained && (items30d.length || items7d.length)) {
      var activeSet = {};
      var base = items30d.length ? items30d : items7d;
      for (var i = 0; i < base.length; i++) {
        activeSet[base[i].muscle] = true;
      }
      for (var j = 0; j < MUSCLE_IDS.length; j++) {
        if (!activeSet[MUSCLE_IDS[j]]) {
          itemsUntrained.push({ muscle: MUSCLE_IDS[j], weight: 0.85, note: t('viz.untrained30d', null, '近 30 天未练') });
        }
      }
    }

    return {
      '7d': { mode: 'volume', items: items7d },
      '30d': { mode: 'volume', items: items30d },
      recovery: { mode: 'recovery', items: itemsRec },
      untrained: { mode: 'untrained', items: itemsUntrained }
    };
  }

  function renderMuscleCard(reviewMuscles) {
    var tabsData = extractMuscleTabsData(reviewMuscles);
    var tabDefs = [
      { id: '7d', label: t('viz.tab7d', null, '近 7 天') },
      { id: '30d', label: t('viz.tab30d', null, '近 30 天') },
      { id: 'recovery', label: t('viz.tabRecovery', null, '恢复中') },
      { id: 'untrained', label: t('viz.tabUntrained', null, '待唤醒') }
    ];

    var activeTab = '7d';
    var card = document.createElement('section');
    card.className = 'dfv-card dfv-muscle-card';
    card.setAttribute('data-component', 'muscle-card');

    var header = document.createElement('div');
    header.className = 'dfv-card-header';

    var titleGroup = document.createElement('div');
    titleGroup.className = 'dfv-card-title-group';
    titleGroup.innerHTML =
      '<h3 class="dfv-card-title">' + escapeHtml(t('viz.muscleTitle', null, '肌群训练分布')) + '</h3>' +
      '<p class="dfv-card-subtitle">' + escapeHtml(t('viz.muscleSub', null, '覆盖频次、48h 恢复窗口与待唤醒提示')) + '</p>';

    var tabsEl = document.createElement('div');
    tabsEl.className = 'dfv-tabs';
    tabsEl.setAttribute('role', 'tablist');

    var body = document.createElement('div');
    body.className = 'dfv-muscle-body';

    var figureEl = document.createElement('div');
    figureEl.className = 'dfv-muscle-figure';

    var panelEl = document.createElement('div');
    panelEl.className = 'dfv-muscle-panel';

    body.appendChild(figureEl);
    body.appendChild(panelEl);
    header.appendChild(titleGroup);
    header.appendChild(tabsEl);
    card.appendChild(header);
    card.appendChild(body);

    function highlightMuscle(muscleId) {
      var paths = figureEl.querySelectorAll('.dfv-muscle-path');
      var rows = panelEl.querySelectorAll('[data-muscle]');
      var i;
      for (i = 0; i < paths.length; i++) {
        paths[i].classList.toggle('is-highlighted', Boolean(muscleId && paths[i].getAttribute('data-muscle') === muscleId));
      }
      for (i = 0; i < rows.length; i++) {
        rows[i].classList.toggle('is-highlighted', Boolean(muscleId && rows[i].getAttribute('data-muscle') === muscleId));
      }
    }

    function bindHoverSync() {
      var svgPaths = figureEl.querySelectorAll('.dfv-muscle-path');
      var listItems = panelEl.querySelectorAll('[data-muscle]');
      var i;
      for (i = 0; i < svgPaths.length; i++) {
        (function (el) {
          var m = el.getAttribute('data-muscle');
          el.addEventListener('mouseenter', function () { highlightMuscle(m); });
          el.addEventListener('mouseleave', function () { highlightMuscle(null); });
        })(svgPaths[i]);
      }
      for (i = 0; i < listItems.length; i++) {
        (function (el) {
          var m = el.getAttribute('data-muscle');
          el.addEventListener('mouseenter', function () { highlightMuscle(m); });
          el.addEventListener('mouseleave', function () { highlightMuscle(null); });
        })(listItems[i]);
      }
    }

    function renderActiveTab() {
      var current = tabsData[activeTab] || { mode: 'volume', items: [] };
      var weights = {};
      var i;
      for (i = 0; i < current.items.length; i++) {
        weights[current.items[i].muscle] = current.items[i].weight;
      }

      var buttons = tabsEl.querySelectorAll('.dfv-tab');
      for (i = 0; i < buttons.length; i++) {
        var isCurrent = buttons[i].getAttribute('data-tab') === activeTab;
        buttons[i].classList.toggle('is-active', isCurrent);
        buttons[i].setAttribute('aria-selected', isCurrent ? 'true' : 'false');
      }

      figureEl.innerHTML = renderMiniBodySvg(weights, {
        size: 'full',
        mode: current.mode,
        showLabels: true
      });

      if (!current.items.length) {
        var emptyText =
          activeTab === 'recovery' ? t('viz.emptyRecovery', null, '当前没有处于恢复期的肌群，状态充沛。')
            : activeTab === 'untrained' ? t('viz.emptyUntrained', null, '全部主要肌群均已覆盖，保持均衡！')
              : t('viz.emptyVolume', null, '该时间窗口暂无训练记录。');
        panelEl.innerHTML = '<div class="dfv-empty">' + escapeHtml(emptyText) + '</div>';
        return;
      }

      if (current.mode === 'volume') {
        var barsHtml = '<div class="dfv-bar-list">';
        for (i = 0; i < current.items.length; i++) {
          var item = current.items[i];
          var pct = Math.max(8, Math.round(item.weight * 100));
          barsHtml +=
            '<div class="dfv-bar-row" data-muscle="' + item.muscle + '">' +
              '<div class="dfv-bar-meta">' +
                '<span class="dfv-bar-name">' + escapeHtml(MUSCLE_LABELS[item.muscle] || item.muscle) + '</span>' +
                '<span class="dfv-bar-val">' + escapeHtml(item.label) + '</span>' +
              '</div>' +
              '<div class="dfv-bar-track">' +
                '<div class="dfv-bar-fill" style="width:' + pct + '%"></div>' +
              '</div>' +
            '</div>';
        }
        barsHtml += '</div>';
        panelEl.innerHTML = barsHtml;
      } else {
        var pillModifier = current.mode === 'recovery' ? 'dfv-pill--recovery' : 'dfv-pill--untrained';
        var pillsHtml = '<div class="dfv-pill-grid">';
        for (i = 0; i < current.items.length; i++) {
          var pItem = current.items[i];
          pillsHtml +=
            '<div class="dfv-pill ' + pillModifier + '" data-muscle="' + pItem.muscle + '">' +
              '<span class="dfv-pill-dot"></span>' +
              '<span class="dfv-pill-name">' + escapeHtml(MUSCLE_LABELS[pItem.muscle] || pItem.muscle) + '</span>' +
              (pItem.note ? '<span class="dfv-pill-note">' + escapeHtml(pItem.note) + '</span>' : '') +
            '</div>';
        }
        pillsHtml += '</div>';
        panelEl.innerHTML = pillsHtml;
      }

      bindHoverSync();
    }

    for (var tabIndex = 0; tabIndex < tabDefs.length; tabIndex++) {
      (function (def) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'dfv-tab';
        btn.setAttribute('role', 'tab');
        btn.setAttribute('data-tab', def.id);
        btn.textContent = def.label;
        btn.addEventListener('click', function () {
          if (activeTab === def.id) return;
          activeTab = def.id;
          renderActiveTab();
        });
        tabsEl.appendChild(btn);
      })(tabDefs[tabIndex]);
    }

    renderActiveTab();
    return card;
  }

  function computeHeatmapLevel(sessions, minutes, explicitLevel) {
    if (typeof explicitLevel === 'number' && isFinite(explicitLevel)) {
      return Math.max(0, Math.min(4, Math.round(explicitLevel)));
    }
    if (sessions <= 0 && minutes <= 0) return 0;
    if (minutes >= 60 || sessions >= 3) return 4;
    if (minutes >= 40 || sessions >= 2) return 3;
    if (minutes >= 20) return 2;
    return 1;
  }

  function normalizeHeatmapInput(reviewHeatmap, options) {
    var byDate = {};
    var maxDate = null;
    var items = null;

    if (Array.isArray(reviewHeatmap)) {
      items = reviewHeatmap;
    } else if (reviewHeatmap && typeof reviewHeatmap === 'object') {
      items = reviewHeatmap.days || reviewHeatmap.cells || reviewHeatmap.items || reviewHeatmap.data || null;
      if (!items) {
        for (var k in reviewHeatmap) {
          if (!Object.prototype.hasOwnProperty.call(reviewHeatmap, k)) continue;
          var parsedK = parseDateISO(k);
          if (!parsedK) continue;
          var v = reviewHeatmap[k];
          var sessions = typeof v === 'number' ? v : (v && (v.sessions || v.count || 0)) || 0;
          var minutes = (v && (v.minutes || v.duration_minutes || v.duration || 0)) || 0;
          var lvl = computeHeatmapLevel(sessions, minutes, v && (v.level != null ? v.level : v.intensity));
          byDate[k] = { date: k, sessions: sessions, minutes: Math.round(minutes), level: lvl };
          if (!maxDate || parsedK > maxDate) maxDate = parsedK;
        }
      }
    }

    if (Array.isArray(items)) {
      for (var i = 0; i < items.length; i++) {
        var row = items[i];
        if (!row || typeof row !== 'object') continue;
        var ds = row.date || row.day;
        var parsed = parseDateISO(ds);
        if (!parsed) continue;
        var key = formatDateISO(parsed);
        var s = Number(row.sessions != null ? row.sessions : (row.count != null ? row.count : 0)) || 0;
        var m = Number(row.minutes != null ? row.minutes : (row.duration_minutes != null ? row.duration_minutes : (row.duration != null ? row.duration : 0))) || 0;
        var l = computeHeatmapLevel(s, m, row.level != null ? row.level : row.intensity);
        byDate[key] = { date: key, sessions: s, minutes: Math.round(m), level: l };
        if (!maxDate || parsed > maxDate) maxDate = parsed;
      }
    }

    var endDate =
      parseDateISO(options && options.endDate) ||
      parseDateISO(reviewHeatmap && (reviewHeatmap.end_date || reviewHeatmap.endDate)) ||
      maxDate ||
      new Date();

    endDate = new Date(endDate.getFullYear(), endDate.getMonth(), endDate.getDate());
    return { byDate: byDate, endDate: endDate };
  }

  function renderHeatmapCard(reviewHeatmap, options) {
    var opts = options || {};
    var normalized = normalizeHeatmapInput(reviewHeatmap, opts);
    var byDate = normalized.byDate;
    var endDate = normalized.endDate;

    var startDate = new Date(endDate.getFullYear(), endDate.getMonth(), endDate.getDate() - 364);
    var startOffset = (startDate.getDay() + 6) % 7;

    var weeks = [];
    var currentWeek = [];
    for (var p = 0; p < startOffset; p++) {
      currentWeek.push(null);
    }

    var totalActiveDays = 0;
    var totalSessions = 0;
    var totalMinutes = 0;

    for (var dIdx = 0; dIdx < 365; dIdx++) {
      var cur = new Date(startDate.getFullYear(), startDate.getMonth(), startDate.getDate() + dIdx);
      var iso = formatDateISO(cur);
      var entry = byDate[iso] || { date: iso, sessions: 0, minutes: 0, level: 0 };
      if (entry.level > 0 || entry.sessions > 0 || entry.minutes > 0) {
        totalActiveDays++;
        totalSessions += entry.sessions;
        totalMinutes += entry.minutes;
      }
      currentWeek.push({
        date: iso,
        month: cur.getMonth() + 1,
        dayOfMonth: cur.getDate(),
        weekdayIndex: (cur.getDay() + 6) % 7,
        sessions: entry.sessions,
        minutes: entry.minutes,
        level: entry.level
      });
      if (currentWeek.length === 7) {
        weeks.push(currentWeek);
        currentWeek = [];
      }
    }
    if (currentWeek.length > 0) {
      while (currentWeek.length < 7) currentWeek.push(null);
      weeks.push(currentWeek);
    }

    var card = document.createElement('section');
    card.className = 'dfv-card dfv-heatmap-card';
    card.setAttribute('data-component', 'heatmap-card');

    var header = document.createElement('div');
    header.className = 'dfv-card-header';
    header.innerHTML =
      '<div class="dfv-card-title-group">' +
        '<h3 class="dfv-card-title">' + escapeHtml(t('viz.heatmapTitle', null, '年度打卡热力图')) + '</h3>' +
        '<p class="dfv-card-subtitle">' + escapeHtml(t('viz.heatmapSub', null, '近 365 天训练节奏与强度')) + '</p>' +
      '</div>' +
      '<div class="dfv-heatmap-stats">' +
        '<span class="dfv-heatmap-stat">' + t('viz.heatmapDays', { n: totalActiveDays }, '打卡 <strong>' + totalActiveDays + '</strong> 天') + '</span>' +
        '<span class="dfv-heatmap-stat">' + t('viz.heatmapSessions', { n: totalSessions }, '累计 <strong>' + totalSessions + '</strong> 节') + '</span>' +
        '<span class="dfv-heatmap-stat">' + t('viz.heatmapMinutes', { n: totalMinutes }, '共 <strong>' + totalMinutes + '</strong> 分钟') + '</span>' +
      '</div>';

    var scrollWrap = document.createElement('div');
    scrollWrap.className = 'dfv-heatmap-scroll';

    var inner = document.createElement('div');
    inner.className = 'dfv-heatmap-inner';

    var monthsRow = document.createElement('div');
    monthsRow.className = 'dfv-heatmap-months';
    var colStride = 15;
    var lastMonth = -1;
    var lastLabelCol = -4;
    for (var w = 0; w < weeks.length; w++) {
      var firstValid = null;
      for (var r = 0; r < 7; r++) {
        if (weeks[w][r]) {
          firstValid = weeks[w][r];
          break;
        }
      }
      if (!firstValid) continue;
      if (firstValid.month !== lastMonth) {
        if (w - lastLabelCol >= 3) {
          var mLabel = document.createElement('span');
          mLabel.className = 'dfv-heatmap-month-label';
          mLabel.style.left = (w * colStride) + 'px';
          mLabel.textContent = getLang() !== 'zh' ? MONTH_SHORT_EN[firstValid.month - 1] : (firstValid.month + '月');
          monthsRow.appendChild(mLabel);
          lastLabelCol = w;
        }
        lastMonth = firstValid.month;
      }
    }

    var gridWrap = document.createElement('div');
    gridWrap.className = 'dfv-heatmap-grid-wrap';

    var weekdaysEl = document.createElement('div');
    weekdaysEl.className = 'dfv-heatmap-weekdays';
    weekdaysEl.setAttribute('aria-hidden', 'true');
    var wdLabels = t('viz.weekdaysShort', null, '一,三,五').split(',');
    weekdaysEl.innerHTML =
      '<span>' + escapeHtml(wdLabels[0] || '') + '</span><span></span><span>' + escapeHtml(wdLabels[1] || '') + '</span><span></span><span>' + escapeHtml(wdLabels[2] || '') + '</span><span></span><span></span>';

    var weeksEl = document.createElement('div');
    weeksEl.className = 'dfv-heatmap-weeks';
    weeksEl.setAttribute('role', 'grid');
    weeksEl.setAttribute('aria-label', t('viz.heatmapAria', null, '近 365 天打卡热力图'));

    var tooltip = document.createElement('div');
    tooltip.className = 'dfv-tooltip';
    tooltip.setAttribute('role', 'tooltip');

    var selectedDate = opts.selectedDate || null;

    var weekdayNames = getLang() !== 'zh' ? WEEKDAY_EN : WEEKDAY_CN;
    function showTooltip(cellEl, day) {
      var detailText = day.sessions > 0 || day.minutes > 0
        ? t('viz.heatmapDetail', { s: day.sessions, m: day.minutes }, day.sessions + ' 节 · ' + day.minutes + ' 分钟')
        : t('viz.heatmapRest', null, '休息日 · 0 节');
      tooltip.innerHTML =
        '<div class="dfv-tooltip-date">' + escapeHtml(day.date + ' ' + weekdayNames[day.weekdayIndex]) + '</div>' +
        '<div class="dfv-tooltip-detail">' + escapeHtml(detailText) + '</div>';
      tooltip.classList.add('is-visible');

      var cardRect = card.getBoundingClientRect();
      var cellRect = cellEl.getBoundingClientRect();
      var tipW = tooltip.offsetWidth || 120;
      var tipH = tooltip.offsetHeight || 42;
      var left = (cellRect.left - cardRect.left) + (cellRect.width / 2) - (tipW / 2);
      var top = (cellRect.top - cardRect.top) - tipH - 8;

      if (left < 8) left = 8;
      if (left + tipW > cardRect.width - 8) left = Math.max(8, cardRect.width - tipW - 8);
      if (top < 6) top = (cellRect.bottom - cardRect.top) + 8;

      tooltip.style.left = Math.round(left) + 'px';
      tooltip.style.top = Math.round(top) + 'px';
    }

    function hideTooltip() {
      tooltip.classList.remove('is-visible');
    }

    function selectCell(cellEl, day) {
      var prev = weeksEl.querySelector('.dfv-heatmap-cell.is-selected');
      if (prev) prev.classList.remove('is-selected');
      cellEl.classList.add('is-selected');
      selectedDate = day.date;
      if (typeof opts.onSelectDate === 'function') {
        opts.onSelectDate(day.date, {
          date: day.date,
          sessions: day.sessions,
          minutes: day.minutes,
          level: day.level
        });
      }
    }

    for (var wi = 0; wi < weeks.length; wi++) {
      var colEl = document.createElement('div');
      colEl.className = 'dfv-heatmap-col';

      for (var ri = 0; ri < 7; ri++) {
        var day = weeks[wi][ri];
        var cell = document.createElement('button');
        cell.type = 'button';
        cell.className = 'dfv-heatmap-cell';

        if (!day) {
          cell.classList.add('is-pad');
          cell.tabIndex = -1;
          cell.setAttribute('aria-hidden', 'true');
        } else {
          cell.setAttribute('data-date', day.date);
          cell.setAttribute('data-level', String(day.level));
          cell.setAttribute(
            'aria-label',
            day.date + '，' + day.sessions + ' 节，' + day.minutes + ' 分钟'
          );
          if (selectedDate && selectedDate === day.date) {
            cell.classList.add('is-selected');
          }
          (function (cEl, dObj) {
            cEl.addEventListener('mouseenter', function () { showTooltip(cEl, dObj); });
            cEl.addEventListener('focus', function () { showTooltip(cEl, dObj); });
            cEl.addEventListener('mouseleave', hideTooltip);
            cEl.addEventListener('blur', hideTooltip);
            cEl.addEventListener('click', function () { selectCell(cEl, dObj); });
          })(cell, day);
        }
        colEl.appendChild(cell);
      }
      weeksEl.appendChild(colEl);
    }

    gridWrap.appendChild(weekdaysEl);
    gridWrap.appendChild(weeksEl);
    inner.appendChild(monthsRow);
    inner.appendChild(gridWrap);
    scrollWrap.appendChild(inner);

    var footer = document.createElement('div');
    footer.className = 'dfv-heatmap-footer';
    footer.innerHTML =
      '<span>' + escapeHtml(t('viz.heatmapHint', null, '点击任意日期查看当日训练')) + '</span>' +
      '<div class="dfv-heatmap-legend">' +
        '<span>' + escapeHtml(t('viz.heatmapLess', null, '少')) + '</span>' +
        '<span class="dfv-heatmap-legend-cell" data-level="0"></span>' +
        '<span class="dfv-heatmap-legend-cell" data-level="1"></span>' +
        '<span class="dfv-heatmap-legend-cell" data-level="2"></span>' +
        '<span class="dfv-heatmap-legend-cell" data-level="3"></span>' +
        '<span class="dfv-heatmap-legend-cell" data-level="4"></span>' +
        '<span>' + escapeHtml(t('viz.heatmapMore', null, '多')) + '</span>' +
      '</div>';

    card.appendChild(header);
    card.appendChild(scrollWrap);
    card.appendChild(footer);
    card.appendChild(tooltip);

    if (typeof global.requestAnimationFrame === 'function') {
      global.requestAnimationFrame(function () {
        if (scrollWrap.scrollWidth > scrollWrap.clientWidth) {
          scrollWrap.scrollLeft = scrollWrap.scrollWidth;
        }
      });
    }

    return card;
  }

  function drawMuscleCanvas(ctx, opts) {
    if (!ctx) return false;
    var o = opts || {};
    var x = Number(o.x) || 0;
    var y = Number(o.y) || 0;
    var w = Number(o.width) || 210;
    var h = Number(o.height) || 198;
    var theme = o.theme === 'light' ? 'light' : (o.theme === 'photo' ? 'photo' : 'dark');
    var showLabels = Boolean(o.showLabels);
    var fullBodyFallback = o.fullBodyFallback !== false;

    var weights = normalizeMuscleWeights(o.muscles);
    var hasActive = false;
    for (var k in weights) {
      if (Object.prototype.hasOwnProperty.call(weights, k) && weights[k] > 0) {
        hasActive = true;
        break;
      }
    }
    if (!hasActive && fullBodyFallback) {
      for (var m = 0; m < MUSCLE_IDS.length; m++) {
        weights[MUSCLE_IDS[m]] = 0.56;
      }
    }

    var palette = theme === 'light'
      ? {
          outlineFill: 'rgba(15, 23, 42, 0.045)',
          outlineStroke: 'rgba(15, 23, 42, 0.24)',
          detailStroke: 'rgba(15, 23, 42, 0.14)',
          inactiveFill: 'rgba(15, 23, 42, 0.06)',
          activeRgb: [13, 148, 136],
          activeStroke: 'rgba(15, 118, 110, 0.78)',
          cardioRing: 'rgba(13, 148, 136, 0.9)',
          cardioPulse: '#ffffff',
          label: 'rgba(15, 23, 42, 0.56)'
        }
      : theme === 'photo'
        ? {
            outlineFill: 'rgba(255, 255, 255, 0.07)',
            outlineStroke: 'rgba(255, 255, 255, 0.34)',
            detailStroke: 'rgba(255, 255, 255, 0.18)',
            inactiveFill: 'rgba(255, 255, 255, 0.09)',
            activeRgb: [198, 255, 61],
            activeStroke: 'rgba(218, 255, 118, 0.85)',
            cardioRing: 'rgba(198, 255, 61, 0.95)',
            cardioPulse: '#0b1016',
            label: 'rgba(255, 255, 255, 0.72)'
          }
        : {
            outlineFill: 'rgba(255, 255, 255, 0.045)',
            outlineStroke: 'rgba(255, 255, 255, 0.26)',
            detailStroke: 'rgba(255, 255, 255, 0.14)',
            inactiveFill: 'rgba(255, 255, 255, 0.065)',
            activeRgb: [198, 255, 61],
            activeStroke: 'rgba(198, 255, 61, 0.8)',
            cardioRing: 'rgba(198, 255, 61, 0.92)',
            cardioPulse: '#0b1016',
            label: 'rgba(255, 255, 255, 0.58)'
          };

    var vbW = 210;
    var vbH = showLabels ? 212 : 198;
    var scale = Math.min(w / vbW, h / vbH);
    var offsetX = x + (w - vbW * scale) / 2;
    var offsetY = y + (h - vbH * scale) / 2;

    if (typeof Path2D !== 'function') return false;

    var silhouettePath = new Path2D(SILHOUETTE);
    var frontDetailsPath = new Path2D(
      HAND_LINES +
      ' M44 27 Q48 31 50 30 M44 29 L49 39 L34 37 M34 83 Q45 90 50 103 M35 134 Q38 131 41 136 L39 141 L36 141 Z M34 182 L40 185 M32 190 L30 193 M35 190 L34 194'
    );
    var backDetailsPath = new Path2D(
      HAND_LINES +
      ' M42 22 Q45 26 50 26 M34 136 L41 143 M43 136 L37 144 M34 184 Q37 181 40 184'
    );

    function drawHalf(groups, detailPath) {
      ctx.fillStyle = palette.outlineFill;
      ctx.strokeStyle = palette.outlineStroke;
      ctx.lineWidth = 1.4;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.fill(silhouettePath);
      ctx.stroke(silhouettePath);

      var keys = Object.keys(groups);
      for (var i = 0; i < keys.length; i++) {
        var mKey = keys[i];
        var mWeight = weights[mKey] || 0;
        var mPath = new Path2D(groups[mKey]);
        if (mWeight > 0) {
          var alpha = 0.34 + 0.58 * clamp01(mWeight);
          ctx.fillStyle = 'rgba(' + palette.activeRgb[0] + ',' + palette.activeRgb[1] + ',' + palette.activeRgb[2] + ',' + alpha.toFixed(2) + ')';
          ctx.fill(mPath);
          ctx.strokeStyle = palette.activeStroke;
          ctx.lineWidth = 0.85;
          ctx.stroke(mPath);
        } else {
          ctx.fillStyle = palette.inactiveFill;
          ctx.fill(mPath);
        }
      }

      ctx.strokeStyle = palette.detailStroke;
      ctx.lineWidth = 0.9;
      ctx.stroke(detailPath);
    }

    function drawFigure(rear, tx) {
      var groups = rear ? BACK : FRONT;
      var detailPath = rear ? backDetailsPath : frontDetailsPath;
      ctx.save();
      ctx.translate(tx, 0);
      drawHalf(groups, detailPath);
      ctx.save();
      ctx.translate(100, 0);
      ctx.scale(-1, 1);
      drawHalf(groups, detailPath);
      ctx.restore();
      ctx.restore();
    }

    ctx.save();
    ctx.translate(offsetX, offsetY);
    ctx.scale(scale, scale);

    drawFigure(false, 0);
    drawFigure(true, 110);

    var cardioW = weights.cardio || 0;
    ctx.save();
    ctx.translate(31.5, 6);
    ctx.scale(0.7, 0.7);
    var cardioCircle = new Path2D('M93 20 A12 12 0 1 1 117 20 A12 12 0 1 1 93 20 Z');
    var cardioPulse = new Path2D('M97 20 H101 L103.5 15 L106.5 25 L109 18.5 L110.5 20 H113');
    if (cardioW > 0) {
      ctx.fillStyle = palette.cardioRing;
      ctx.fill(cardioCircle);
      ctx.strokeStyle = palette.cardioPulse;
    } else {
      ctx.fillStyle = palette.inactiveFill;
      ctx.fill(cardioCircle);
      ctx.strokeStyle = palette.outlineStroke;
    }
    ctx.lineWidth = 1.6;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.stroke(cardioPulse);
    ctx.restore();

    if (showLabels) {
      ctx.fillStyle = palette.label;
      ctx.font = '600 11px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'alphabetic';
      ctx.fillText(t('viz.front', null, '正面'), 50, 208);
      ctx.fillText(t('viz.back', null, '背面'), 160, 208);
    }

    ctx.restore();
    return true;
  }

  global.DailyFitViz = {
    MUSCLE_LABELS: MUSCLE_LABELS,
    renderMiniBodySvg: renderMiniBodySvg,
    renderMuscleCard: renderMuscleCard,
    renderHeatmapCard: renderHeatmapCard,
    drawMuscleCanvas: drawMuscleCanvas
  };
})(typeof window !== 'undefined' ? window : globalThis);
