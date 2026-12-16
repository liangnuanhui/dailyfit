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

  var MUSCLE_LABELS = Object.freeze({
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
  });

  var WEEKDAY_CN = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];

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

  var FRONT_MUSCLE_PATHS = [
    { muscle: 'shoulders', d: 'M34 39 C26 40 22 46 21 55 L29 56 C30 50 32 46 37 45 Z' },
    { muscle: 'shoulders', d: 'M66 39 C74 40 78 46 79 55 L71 56 C70 50 68 46 63 45 Z' },
    { muscle: 'chest', d: 'M36 45 L49 45 L49 62 C43 63 36 60 33 55 C33 50 34 47 36 45 Z' },
    { muscle: 'chest', d: 'M64 45 L51 45 L51 62 C57 63 64 60 67 55 C67 50 66 47 64 45 Z' },
    { muscle: 'arms', d: 'M21 57 L29 58 L26 84 L19 83 Z' },
    { muscle: 'arms', d: 'M79 57 L71 58 L74 84 L81 83 Z' },
    { muscle: 'arms', d: 'M19 86 L25 87 L21 112 L15 110 Z' },
    { muscle: 'arms', d: 'M81 86 L75 87 L79 112 L85 110 Z' },
    { muscle: 'core', d: 'M37 64 L63 64 L60 99 C54 103 46 103 40 99 Z' },
    { muscle: 'quads', d: 'M35 103 L48 106 L46 146 L35 145 C32 132 32 116 35 103 Z' },
    { muscle: 'quads', d: 'M65 103 L52 106 L54 146 L65 145 C68 132 68 116 65 103 Z' },
    { muscle: 'calves', d: 'M36 151 L45 151 L43 185 L37 185 Z' },
    { muscle: 'calves', d: 'M64 151 L55 151 L57 185 L63 185 Z' }
  ];

  var BACK_MUSCLE_PATHS = [
    { muscle: 'shoulders', d: 'M144 39 C136 40 132 46 131 55 L139 56 C140 50 142 46 147 45 Z' },
    { muscle: 'shoulders', d: 'M176 39 C184 40 188 46 189 55 L181 56 C180 50 178 46 173 45 Z' },
    { muscle: 'back', d: 'M152 34 L168 34 L175 45 L172 68 L166 94 L154 94 L148 68 L145 45 Z' },
    { muscle: 'arms', d: 'M131 57 L139 58 L136 84 L129 83 Z' },
    { muscle: 'arms', d: 'M189 57 L181 58 L184 84 L191 83 Z' },
    { muscle: 'arms', d: 'M129 86 L135 87 L131 112 L125 110 Z' },
    { muscle: 'arms', d: 'M191 86 L185 87 L189 112 L195 110 Z' },
    { muscle: 'glutes', d: 'M144 96 L159 96 L159 116 C151 118 144 114 142 106 Z' },
    { muscle: 'glutes', d: 'M176 96 L161 96 L161 116 C169 118 176 114 178 106 Z' },
    { muscle: 'hamstrings', d: 'M143 118 L158 119 L156 147 L145 147 Z' },
    { muscle: 'hamstrings', d: 'M177 118 L162 119 L164 147 L175 147 Z' },
    { muscle: 'calves', d: 'M145 151 L156 151 C157 163 155 174 153 185 L147 185 C144 174 143 163 145 151 Z' },
    { muscle: 'calves', d: 'M175 151 L164 151 C163 163 165 174 167 185 L173 185 C176 174 177 163 175 151 Z' }
  ];

  function buildMusclePathSvg(item, weights) {
    var w = weights[item.muscle] || 0;
    var level = weightToLevel(w);
    var active = level > 0 ? 'true' : 'false';
    var label = MUSCLE_LABELS[item.muscle] || item.muscle;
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
    var ariaLabel = options.title || '肌群分布人体图';

    var weights = normalizeMuscleWeights(muscles);
    var cardioW = weights.cardio || 0;
    var cardioLevel = weightToLevel(cardioW);
    var cardioActive = cardioLevel > 0 ? 'true' : 'false';

    var frontPaths = '';
    var backPaths = '';
    var i;
    for (i = 0; i < FRONT_MUSCLE_PATHS.length; i++) {
      frontPaths += buildMusclePathSvg(FRONT_MUSCLE_PATHS[i], weights);
    }
    for (i = 0; i < BACK_MUSCLE_PATHS.length; i++) {
      backPaths += buildMusclePathSvg(BACK_MUSCLE_PATHS[i], weights);
    }

    var viewBoxHeight = showLabels ? 212 : 198;

    return (
      '<svg class="dfv-body-svg dfv-body-svg--' + size + extraClass + '"' +
      ' viewBox="0 0 210 ' + viewBoxHeight + '"' +
      ' data-size="' + size + '" data-mode="' + mode + '"' +
      ' role="img" aria-label="' + escapeHtml(ariaLabel) + '"' +
      ' xmlns="http://www.w3.org/2000/svg">' +
        '<g class="dfv-body-front">' +
          '<circle class="dfv-body-outline" cx="50" cy="20" r="11" />' +
          '<path class="dfv-body-outline" d="M45 31 L55 31 L57 38 L43 38 Z" />' +
          '<path class="dfv-body-outline" d="M35 186 L43 186 L44 193 L33 193 Z M57 186 L65 186 L67 193 L56 193 Z" />' +
          frontPaths +
        '</g>' +
        '<g class="dfv-body-back">' +
          '<circle class="dfv-body-outline" cx="160" cy="20" r="11" />' +
          '<path class="dfv-body-outline" d="M155 31 L165 31 L167 38 L153 38 Z" />' +
          '<path class="dfv-body-outline" d="M145 186 L153 186 L154 193 L143 193 Z M167 186 L175 186 L177 193 L166 193 Z" />' +
          backPaths +
        '</g>' +
        '<g class="dfv-cardio-group" data-muscle="cardio" data-active="' + cardioActive + '">' +
          '<path class="dfv-muscle-path dfv-cardio-badge" data-muscle="cardio"' +
            ' data-level="' + cardioLevel + '" data-active="' + cardioActive + '"' +
            ' data-weight="' + cardioW.toFixed(2) + '"' +
            ' d="M93 20 A12 12 0 1 1 117 20 A12 12 0 1 1 93 20 Z">' +
            '<title>' + escapeHtml(MUSCLE_LABELS.cardio) + '</title>' +
          '</path>' +
          '<path class="dfv-cardio-pulse" d="M97 20 H101 L103.5 15 L106.5 25 L109 18.5 L110.5 20 H113" />' +
        '</g>' +
        (showLabels
          ? '<text class="dfv-body-view-label" x="50" y="207">正面</text>' +
            '<text class="dfv-body-view-label" x="160" y="207">背面</text>'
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
    if (sessions != null && sessions > 0) parts.push(sessions + ' 节');
    if (sets != null && sets > 0) parts.push(sets + ' 组');
    if (minutes != null && minutes > 0) parts.push(Math.round(minutes) + ' 分钟');
    if (!parts.length && value > 0) {
      parts.push(value <= 1 && value % 1 !== 0 ? Math.round(value * 100) + '%' : String(value));
    }
    return {
      muscle: key,
      value: value,
      label: parts.join(' · ') || '已练'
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
          list.push({ muscle: entry, value: 1, label: '已练' });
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
            label: entry.toFixed(entry % 1 === 0 ? 0 : 1) + ' 刺激分'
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
        note = '约 ' + Math.max(1, Math.round(entry.remaining_hours)) + 'h 恢复';
      } else if (hrs !== null) {
        note = hrs === 0 ? '今日已练' : Math.round(hrs) + 'h 前训练';
      } else {
        note = '恢复中';
      }
    } else {
      var days = typeof entry.daysSince === 'number' ? entry.daysSince
        : (typeof entry.days_since === 'number' ? entry.days_since
          : (typeof entry.days_ago === 'number' ? entry.days_ago : null));
      if (days !== null) {
        note = Math.round(days) + ' 天未练';
      } else if (entry.daysSince === null) {
        note = '尚未练过';
      } else {
        note = '待唤醒';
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
          list.push({ muscle: entry, weight: 0.85, note: mode === 'recovery' ? '恢复中' : '近期未练' });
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
            note: mode === 'recovery' ? '恢复中' : (typeof entry === 'number' && entry > 1 ? entry + ' 天未练' : '近期未练')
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
          itemsUntrained.push({ muscle: MUSCLE_IDS[j], weight: 0.85, note: '近 30 天未练' });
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
      { id: '7d', label: '近 7 天' },
      { id: '30d', label: '近 30 天' },
      { id: 'recovery', label: '恢复中' },
      { id: 'untrained', label: '待唤醒' }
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
      '<h3 class="dfv-card-title">肌群训练分布</h3>' +
      '<p class="dfv-card-subtitle">覆盖频次、48h 恢复窗口与待唤醒提示</p>';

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
          activeTab === 'recovery' ? '当前没有处于恢复期的肌群，状态充沛。'
            : activeTab === 'untrained' ? '全部主要肌群均已覆盖，保持均衡！'
              : '该时间窗口暂无训练记录。';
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

    for (var t = 0; t < tabDefs.length; t++) {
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
      })(tabDefs[t]);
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
        '<h3 class="dfv-card-title">年度打卡热力图</h3>' +
        '<p class="dfv-card-subtitle">近 365 天训练节奏与强度</p>' +
      '</div>' +
      '<div class="dfv-heatmap-stats">' +
        '<span class="dfv-heatmap-stat">打卡 <strong>' + totalActiveDays + '</strong> 天</span>' +
        '<span class="dfv-heatmap-stat">累计 <strong>' + totalSessions + '</strong> 节</span>' +
        '<span class="dfv-heatmap-stat">共 <strong>' + totalMinutes + '</strong> 分钟</span>' +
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
          mLabel.textContent = firstValid.month + '月';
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
    weekdaysEl.innerHTML =
      '<span>一</span><span></span><span>三</span><span></span><span>五</span><span></span><span></span>';

    var weeksEl = document.createElement('div');
    weeksEl.className = 'dfv-heatmap-weeks';
    weeksEl.setAttribute('role', 'grid');
    weeksEl.setAttribute('aria-label', '近 365 天打卡热力图');

    var tooltip = document.createElement('div');
    tooltip.className = 'dfv-tooltip';
    tooltip.setAttribute('role', 'tooltip');

    var selectedDate = opts.selectedDate || null;

    function showTooltip(cellEl, day) {
      var detailText = day.sessions > 0 || day.minutes > 0
        ? day.sessions + ' 节 · ' + day.minutes + ' 分钟'
        : '休息日 · 0 节';
      tooltip.innerHTML =
        '<div class="dfv-tooltip-date">' + escapeHtml(day.date + ' ' + WEEKDAY_CN[day.weekdayIndex]) + '</div>' +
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
      '<span>点击任意日期查看当日训练</span>' +
      '<div class="dfv-heatmap-legend" aria-label="强度图例 0 到 4">' +
        '<span>少</span>' +
        '<span class="dfv-heatmap-legend-cell" data-level="0" title="0 级（休息）"></span>' +
        '<span class="dfv-heatmap-legend-cell" data-level="1" title="1 级（轻度）"></span>' +
        '<span class="dfv-heatmap-legend-cell" data-level="2" title="2 级（中等）"></span>' +
        '<span class="dfv-heatmap-legend-cell" data-level="3" title="3 级（较高）"></span>' +
        '<span class="dfv-heatmap-legend-cell" data-level="4" title="4 级（高强度）"></span>' +
        '<span>多</span>' +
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

  global.DailyFitViz = {
    MUSCLE_LABELS: MUSCLE_LABELS,
    renderMiniBodySvg: renderMiniBodySvg,
    renderMuscleCard: renderMuscleCard,
    renderHeatmapCard: renderHeatmapCard
  };
})(typeof window !== 'undefined' ? window : globalThis);
