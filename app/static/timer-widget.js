(function (global) {
  'use strict';

  var MODES = {
    COUNTDOWN: 'countdown',
    HIIT: 'hiit',
    STOPWATCH: 'stopwatch'
  };

  var PRESETS = [
    { label: '30s', sec: 30 },
    { label: '45s', sec: 45 },
    { label: '60s', sec: 60 },
    { label: '90s', sec: 90 },
    { label: '3min', sec: 180 },
    { label: '5min', sec: 300 }
  ];

  var MAX_LAPS = 6;
  var TICK_MS = 60;

  var state = {
    mounted: false,
    isOpen: false,
    mode: MODES.COUNTDOWN,
    running: false,
    muted: false,
    phase: 'work', // 'work' | 'rest' | 'done'

    cdTotalMs: 60000,
    cdRemainMs: 60000,

    hiitWorkSec: 40,
    hiitRestSec: 20,
    hiitRounds: 8,
    hiitRound: 1,
    hiitRemainMs: 40000,
    hiitPhaseTotalMs: 40000,

    swElapsedMs: 0,
    swLapCount: 0,
    swLastLapMs: 0,
    swLaps: [],

    anchorAt: 0,
    tickId: null,
    lastBeepSec: null,
    wakeLock: null
  };

  var dom = {};
  var audioCtx = null;
  var output = null;
  var volumeKey = 'dailyfit.timer.volume';
  var volume = 75;
  try {
    var saved = global.localStorage.getItem(volumeKey);
    if (saved !== null && Number(saved) > 0) volume = clamp(saved, 1, 100);
  } catch (_) { /* Storage may be disabled. */ }

  function updateVolume() {
    if (output) output.gain.value = state.muted ? 0 : volume / 100;
  }

  function now() {
    return typeof performance !== 'undefined' && performance.now
      ? performance.now()
      : Date.now();
  }

  function clamp(num, min, max) {
    var n = Number(num);
    if (!isFinite(n)) return min;
    return Math.min(max, Math.max(min, Math.round(n)));
  }

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function formatClock(ms, showTenths) {
    var safeMs = Math.max(0, ms);
    if (showTenths) {
      var totalTenths = Math.floor(safeMs / 100);
      var tenths = totalTenths % 10;
      var totalSec = Math.floor(totalTenths / 10);
      var mins = Math.floor(totalSec / 60);
      var secs = totalSec % 60;
      return pad2(mins) + ':' + pad2(secs) + '.' + tenths;
    }
    var ceilSec = Math.ceil(safeMs / 1000);
    var m = Math.floor(ceilSec / 60);
    var s = ceilSec % 60;
    return pad2(m) + ':' + pad2(s);
  }

  function getAudioCtx() {
    if (state.muted) return null;
    try {
      var Ctx = global.AudioContext || global.webkitAudioContext;
      if (!Ctx) return null;
      if (!audioCtx) {
        audioCtx = new Ctx();
        output = audioCtx.createGain();
        output.connect(audioCtx.destination);
        updateVolume();
      }
      if (audioCtx.state === 'suspended') {
        audioCtx.resume().catch(function () {});
      }
      return audioCtx;
    } catch (_) {
      return null;
    }
  }

  function playTone(freq, durationSec, delaySec, gainPeak) {
    var ctx = getAudioCtx();
    if (!ctx) return;
    try {
      var start = ctx.currentTime + (delaySec || 0);
      var osc = ctx.createOscillator();
      var gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(freq, start);

      gain.gain.setValueAtTime(0.0001, start);
      // Hold the note before release so the cue remains audible over music.
      gain.gain.linearRampToValueAtTime(gainPeak, start + 0.012);
      gain.gain.setValueAtTime(gainPeak, start + durationSec - 0.065);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + durationSec);

      osc.connect(gain);
      gain.connect(output);
      osc.start(start);
      osc.stop(start + durationSec + 0.02);
    } catch (_) {
      // Ignore audio errors silently
    }
  }

  function beepCountdown() {
    playTone(880, 0.16, 0, 0.60);
  }

  function beepPhaseEnd() {
    playTone(1318.5, 0.28, 0, 0.76);
  }

  function beepComplete() {
    playTone(1046.5, 0.20, 0, 0.74);
    playTone(1568.0, 0.34, 0.24, 0.80);
  }

  function requestWakeLock() {
    if (!state.running) return;
    if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return;
    if (typeof navigator === 'undefined' || !navigator.wakeLock || !navigator.wakeLock.request) return;
    if (state.wakeLock) return;
    try {
      navigator.wakeLock.request('screen').then(function (sentinel) {
        if (!state.running) {
          sentinel.release().catch(function () {});
          return;
        }
        state.wakeLock = sentinel;
        sentinel.addEventListener('release', function () {
          if (state.wakeLock === sentinel) state.wakeLock = null;
        });
      }).catch(function () {});
    } catch (_) {}
  }

  function releaseWakeLock() {
    if (!state.wakeLock) return;
    var sentinel = state.wakeLock;
    state.wakeLock = null;
    try {
      sentinel.release().catch(function () {});
    } catch (_) {}
  }

  function handleVisibilityChange() {
    if (document.visibilityState === 'hidden') {
      releaseWakeLock();
    } else if (document.visibilityState === 'visible' && state.running) {
      tick();
      requestWakeLock();
    }
  }

  function stopTicker() {
    if (state.tickId !== null) {
      clearInterval(state.tickId);
      state.tickId = null;
    }
  }

  function resetHiitState() {
    state.phase = 'work';
    state.hiitRound = 1;
    state.hiitPhaseTotalMs = state.hiitWorkSec * 1000;
    state.hiitRemainMs = state.hiitPhaseTotalMs;
    state.lastBeepSec = null;
  }

  function startTimer() {
    if (state.running) return;
    getAudioCtx();

    if (state.mode === MODES.COUNTDOWN) {
      if (state.cdRemainMs <= 0) state.cdRemainMs = state.cdTotalMs;
      state.phase = 'work';
      state.anchorAt = now() + state.cdRemainMs;
      state.lastBeepSec = null;
    } else if (state.mode === MODES.HIIT) {
      if (state.phase === 'done' || state.hiitRemainMs <= 0) resetHiitState();
      state.anchorAt = now() + state.hiitRemainMs;
      state.lastBeepSec = null;
    } else {
      state.phase = 'work';
      state.anchorAt = now() - state.swElapsedMs;
    }

    state.running = true;
    stopTicker();
    state.tickId = setInterval(tick, TICK_MS);
    requestWakeLock();
    render();
  }

  function pauseTimer() {
    if (!state.running) return;
    var t = now();
    if (state.mode === MODES.COUNTDOWN) {
      state.cdRemainMs = Math.max(0, state.anchorAt - t);
    } else if (state.mode === MODES.HIIT) {
      state.hiitRemainMs = Math.max(0, state.anchorAt - t);
    } else {
      state.swElapsedMs = Math.max(0, t - state.anchorAt);
    }
    state.running = false;
    stopTicker();
    releaseWakeLock();
    render();
  }

  function toggleRun() {
    if (state.running) pauseTimer();
    else startTimer();
  }

  function resetTimer() {
    state.running = false;
    stopTicker();
    releaseWakeLock();
    state.lastBeepSec = null;

    if (state.mode === MODES.COUNTDOWN) {
      state.phase = 'work';
      state.cdRemainMs = state.cdTotalMs;
    } else if (state.mode === MODES.HIIT) {
      resetHiitState();
    } else {
      state.phase = 'work';
      state.swElapsedMs = 0;
      state.swLapCount = 0;
      state.swLastLapMs = 0;
      state.swLaps = [];
    }
    render();
  }

  function checkCountdownBeep(remainMs) {
    var sec = Math.ceil(remainMs / 1000);
    if (sec >= 1 && sec <= 3 && sec !== state.lastBeepSec) {
      state.lastBeepSec = sec;
      beepCountdown();
    }
  }

  function tick() {
    if (!state.running) return;
    var t = now();

    if (state.mode === MODES.COUNTDOWN) {
      var remain = state.anchorAt - t;
      if (remain <= 0) {
        state.cdRemainMs = 0;
        state.running = false;
        state.phase = 'done';
        stopTicker();
        releaseWakeLock();
        beepComplete();
      } else {
        state.cdRemainMs = remain;
        checkCountdownBeep(remain);
      }
    } else if (state.mode === MODES.HIIT) {
      var hiitRem = state.anchorAt - t;
      var phaseSwitched = false;

      while (hiitRem <= 0 && state.running) {
        if (state.phase === 'work') {
          if (state.hiitRound >= state.hiitRounds) {
            state.hiitRemainMs = 0;
            state.running = false;
            state.phase = 'done';
            stopTicker();
            releaseWakeLock();
            beepComplete();
            break;
          }
          if (state.hiitRestSec > 0) {
            state.phase = 'rest';
            state.hiitPhaseTotalMs = state.hiitRestSec * 1000;
          } else {
            state.hiitRound += 1;
            state.phase = 'work';
            state.hiitPhaseTotalMs = state.hiitWorkSec * 1000;
          }
        } else {
          state.hiitRound += 1;
          state.phase = 'work';
          state.hiitPhaseTotalMs = state.hiitWorkSec * 1000;
        }
        state.anchorAt += state.hiitPhaseTotalMs;
        hiitRem = state.anchorAt - t;
        state.lastBeepSec = null;
        phaseSwitched = true;
      }

      if (state.running) {
        state.hiitRemainMs = hiitRem;
        if (phaseSwitched) beepPhaseEnd();
        else checkCountdownBeep(hiitRem);
      }
    } else {
      state.swElapsedMs = Math.max(0, t - state.anchorAt);
    }

    render();
  }

  function selectMode(mode) {
    if (mode === state.mode) return;
    if (mode !== MODES.COUNTDOWN && mode !== MODES.HIIT && mode !== MODES.STOPWATCH) return;
    state.running = false;
    stopTicker();
    releaseWakeLock();
    state.mode = mode;
    state.lastBeepSec = null;
    if (mode === MODES.HIIT) resetHiitState();
    else state.phase = 'work';
    render();
  }

  function applyCountdownSec(sec) {
    var clamped = clamp(sec, 10, 3600);
    state.running = false;
    stopTicker();
    releaseWakeLock();
    state.phase = 'work';
    state.cdTotalMs = clamped * 1000;
    state.cdRemainMs = state.cdTotalMs;
    state.lastBeepSec = null;
    render();
  }

  function adjustCountdown(deltaSec) {
    var deltaMs = deltaSec * 1000;
    if (state.running) {
      var nextRem = Math.max(1000, Math.min(3600000, (state.anchorAt - now()) + deltaMs));
      state.anchorAt = now() + nextRem;
      state.cdRemainMs = nextRem;
      if (nextRem > state.cdTotalMs) state.cdTotalMs = nextRem;
      state.lastBeepSec = null;
    } else {
      var base = state.phase === 'done' ? 0 : state.cdRemainMs;
      var updated = Math.max(10000, Math.min(3600000, base + deltaMs));
      state.cdRemainMs = updated;
      state.cdTotalMs = updated;
      state.phase = 'work';
    }
    render();
  }

  function recordLap() {
    if (state.mode !== MODES.STOPWATCH) return;
    var current = state.running ? Math.max(0, now() - state.anchorAt) : state.swElapsedMs;
    if (current <= 0) return;
    state.swLapCount += 1;
    var delta = Math.max(0, current - state.swLastLapMs);
    state.swLastLapMs = current;
    state.swLaps.unshift({
      index: state.swLapCount,
      deltaMs: delta,
      totalMs: current
    });
    if (state.swLaps.length > MAX_LAPS) state.swLaps.length = MAX_LAPS;
    render();
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function buildDOM() {
    var root = el('aside', 'dft-root');
    root.setAttribute('aria-label', 'DailyFit 跟练计时器');
    root.dataset.phase = state.phase;

    var pill = el('button', 'dft-pill');
    pill.type = 'button';
    pill.setAttribute('aria-label', '展开计时器');
    var pillDot = el('span', 'dft-dot');
    var pillTime = el('span', 'dft-pill-time', '01:00');
    var pillMeta = el('span', 'dft-pill-meta', '计时器');
    pill.append(pillDot, pillTime, pillMeta);
    pill.addEventListener('click', open);

    var panel = el('div', 'dft-panel');

    var head = el('div', 'dft-head');
    var headLeft = el('div', 'dft-head-left');
    var title = el('span', 'dft-title', '跟练计时器');
    var badge = el('span', 'dft-badge', '就绪');
    headLeft.append(title, badge);

    var headActions = el('div', 'dft-head-actions');
    var muteBtn = el('button', 'dft-icon-btn', '🔊');
    muteBtn.type = 'button';
    muteBtn.title = '切换提示音';
    muteBtn.setAttribute('aria-label', '切换提示音');
    muteBtn.setAttribute('aria-pressed', 'false');
    muteBtn.addEventListener('click', function () {
      state.muted = !state.muted;
      if (!state.muted) getAudioCtx();
      updateVolume();
      render();
    });

    var closeBtn = el('button', 'dft-icon-btn', '—');
    closeBtn.type = 'button';
    closeBtn.title = '收起计时器';
    closeBtn.setAttribute('aria-label', '收起计时器');
    closeBtn.addEventListener('click', close);

    headActions.append(muteBtn, closeBtn);
    head.append(headLeft, headActions);

    var body = el('div', 'dft-body');

    var tabs = el('div', 'dft-tabs');
    tabs.setAttribute('role', 'tablist');
    var tabDefs = [
      { id: MODES.COUNTDOWN, label: '倒计时' },
      { id: MODES.HIIT, label: '间歇 HIIT' },
      { id: MODES.STOPWATCH, label: '正计时' }
    ];
    var tabBtns = {};
    tabDefs.forEach(function (item) {
      var btn = el('button', 'dft-tab', item.label);
      btn.type = 'button';
      btn.setAttribute('role', 'tab');
      btn.addEventListener('click', function () { selectMode(item.id); });
      tabs.appendChild(btn);
      tabBtns[item.id] = btn;
    });

    var display = el('div', 'dft-display');
    var timeEl = el('div', 'dft-time', '01:00');
    var subEl = el('div', 'dft-sub', '准备就绪');
    var prog = el('div', 'dft-progress');
    var progBar = el('div', 'dft-progress-bar');
    prog.appendChild(progBar);
    display.append(timeEl, subEl, prog);

    var cdSection = el('div', 'dft-section');
    var presetGrid = el('div', 'dft-presets');
    var presetBtns = [];
    PRESETS.forEach(function (p) {
      var btn = el('button', 'dft-chip', p.label);
      btn.type = 'button';
      btn.dataset.sec = String(p.sec);
      btn.addEventListener('click', function () { applyCountdownSec(p.sec); });
      presetGrid.appendChild(btn);
      presetBtns.push(btn);
    });
    var adjRow = el('div', 'dft-adjust-row');
    var minusBtn = el('button', 'dft-chip', '-10s');
    minusBtn.type = 'button';
    minusBtn.addEventListener('click', function () { adjustCountdown(-10); });
    var plusBtn = el('button', 'dft-chip', '+10s');
    plusBtn.type = 'button';
    plusBtn.addEventListener('click', function () { adjustCountdown(10); });
    adjRow.append(minusBtn, plusBtn);
    cdSection.append(presetGrid, adjRow);

    var hiitSection = el('div', 'dft-section');
    var hiitGrid = el('div', 'dft-hiit-grid');

    function makeHiitField(label, value, min, max, onChange) {
      var wrap = el('label', 'dft-field');
      var lbl = el('span', 'dft-field-label', label);
      var input = el('input', 'dft-input');
      input.type = 'number';
      input.min = String(min);
      input.max = String(max);
      input.value = String(value);
      input.addEventListener('change', function () {
        var v = clamp(input.value, min, max);
        input.value = String(v);
        onChange(v);
      });
      wrap.append(lbl, input);
      return { wrap: wrap, input: input };
    }

    var workField = makeHiitField('运动(秒)', state.hiitWorkSec, 5, 600, function (v) {
      state.hiitWorkSec = v;
      if (!state.running) resetHiitState();
      render();
    });
    var restField = makeHiitField('休息(秒)', state.hiitRestSec, 0, 300, function (v) {
      state.hiitRestSec = v;
      if (!state.running) resetHiitState();
      render();
    });
    var roundField = makeHiitField('轮数', state.hiitRounds, 1, 50, function (v) {
      state.hiitRounds = v;
      if (!state.running) resetHiitState();
      render();
    });
    hiitGrid.append(workField.wrap, restField.wrap, roundField.wrap);
    hiitSection.appendChild(hiitGrid);

    var swSection = el('div', 'dft-section');
    var lapsList = el('ul', 'dft-laps');
    swSection.appendChild(lapsList);

    var actions = el('div', 'dft-actions');
    var startBtn = el('button', 'dft-btn dft-btn-primary', '开始');
    startBtn.type = 'button';
    startBtn.addEventListener('click', toggleRun);

    var lapBtn = el('button', 'dft-btn', '计次');
    lapBtn.type = 'button';
    lapBtn.addEventListener('click', recordLap);

    var resetBtn = el('button', 'dft-btn', '重置');
    resetBtn.type = 'button';
    resetBtn.addEventListener('click', resetTimer);

    actions.append(startBtn, lapBtn, resetBtn);

    var sound = el('div', 'dft-sound');
    var slider = el('input', 'dft-volume');
    slider.type = 'range';
    slider.min = '1';
    slider.max = '100';
    slider.value = String(volume);
    slider.setAttribute('aria-label', '提示音量');
    var level = el('span', 'dft-level', volume + '%');
    var preview = el('button', 'dft-preview', '试听');
    preview.type = 'button';
    slider.addEventListener('input', function () {
      volume = Number(slider.value);
      try { global.localStorage.setItem(volumeKey, String(volume)); } catch (_) {}
      state.muted = false;
      getAudioCtx();
      updateVolume();
      render();
    });
    preview.addEventListener('click', function () {
      if (state.muted || state.running || preview.disabled) return;
      preview.disabled = true;
      beepComplete();
      global.setTimeout(function () { preview.disabled = false; }, 600);
    });
    sound.append(el('span', '', '提示音量'), slider, level, preview);
    body.append(tabs, display, cdSection, hiitSection, swSection, actions, sound);
    panel.append(head, body);
    root.append(pill, panel);

    dom = {
      root: root,
      pillTime: pillTime,
      pillMeta: pillMeta,
      badge: badge,
      muteBtn: muteBtn,
      level: level,
      preview: preview,
      tabBtns: tabBtns,
      timeEl: timeEl,
      subEl: subEl,
      prog: prog,
      progBar: progBar,
      cdSection: cdSection,
      presetBtns: presetBtns,
      hiitSection: hiitSection,
      workInput: workField.input,
      restInput: restField.input,
      roundInput: roundField.input,
      swSection: swSection,
      lapsList: lapsList,
      startBtn: startBtn,
      lapBtn: lapBtn,
      resetBtn: resetBtn
    };
  }

  function render() {
    if (!state.mounted || !dom.root) return;

    dom.root.dataset.phase = state.phase;
    dom.root.classList.toggle('is-open', state.isOpen);
    dom.root.classList.toggle('is-running', state.running);
    dom.root.classList.toggle('is-paused', !state.running && state.phase !== 'done');

    dom.level.textContent = state.muted ? '静音' : volume + '%';
    dom.preview.hidden = state.muted || state.running;
    dom.muteBtn.textContent = state.muted ? '🔇' : '🔊';
    dom.muteBtn.setAttribute('aria-pressed', state.muted ? 'true' : 'false');

    Object.keys(dom.tabBtns).forEach(function (modeKey) {
      var active = modeKey === state.mode;
      dom.tabBtns[modeKey].classList.toggle('is-active', active);
      dom.tabBtns[modeKey].setAttribute('aria-selected', active ? 'true' : 'false');
    });

    dom.cdSection.hidden = state.mode !== MODES.COUNTDOWN;
    dom.hiitSection.hidden = state.mode !== MODES.HIIT;
    dom.swSection.hidden = state.mode !== MODES.STOPWATCH;
    dom.lapBtn.hidden = state.mode !== MODES.STOPWATCH;

    var mainTimeText = '00:00';
    var pillMetaText = '计时器';
    var badgeText = '就绪';
    var subText = '';
    var progressPct = 0;

    if (state.mode === MODES.COUNTDOWN) {
      mainTimeText = formatClock(state.cdRemainMs, false);
      progressPct = state.cdTotalMs > 0
        ? Math.min(100, Math.max(0, (1 - state.cdRemainMs / state.cdTotalMs) * 100))
        : 0;
      if (state.phase === 'done') {
        badgeText = '完成';
        pillMetaText = '已结束';
        subText = '倒计时结束';
      } else if (state.running) {
        badgeText = '进行中';
        pillMetaText = '倒计时';
        subText = '防息屏已开启';
      } else {
        badgeText = state.cdRemainMs < state.cdTotalMs ? '已暂停' : '就绪';
        pillMetaText = '倒计时';
        subText = '总计 ' + formatClock(state.cdTotalMs, false);
      }

      var curTotalSec = Math.round(state.cdTotalMs / 1000);
      dom.presetBtns.forEach(function (btn) {
        btn.classList.toggle('is-active', Number(btn.dataset.sec) === curTotalSec);
      });
    } else if (state.mode === MODES.HIIT) {
      mainTimeText = formatClock(state.hiitRemainMs, false);
      progressPct = state.hiitPhaseTotalMs > 0
        ? Math.min(100, Math.max(0, (1 - state.hiitRemainMs / state.hiitPhaseTotalMs) * 100))
        : 0;
      if (state.phase === 'done') {
        badgeText = '全部完成';
        pillMetaText = 'HIIT 完成';
        subText = '已完成全部 ' + state.hiitRounds + ' 轮';
      } else if (state.phase === 'rest') {
        badgeText = '休息中';
        pillMetaText = '休息 ' + state.hiitRound + '/' + state.hiitRounds;
        subText = '第 ' + state.hiitRound + ' / ' + state.hiitRounds + ' 轮 · 调整呼吸';
      } else {
        badgeText = state.running ? '运动中' : '就绪';
        pillMetaText = '运动 ' + state.hiitRound + '/' + state.hiitRounds;
        subText = '第 ' + state.hiitRound + ' / ' + state.hiitRounds + ' 轮 · 全力跟练';
      }
      dom.workInput.disabled = state.running;
      dom.restInput.disabled = state.running;
      dom.roundInput.disabled = state.running;
    } else {
      mainTimeText = formatClock(state.swElapsedMs, true);
      progressPct = ((state.swElapsedMs % 60000) / 60000) * 100;
      badgeText = state.running ? '计时中' : (state.swElapsedMs > 0 ? '已暂停' : '就绪');
      pillMetaText = '正计时';
      subText = state.swLapCount > 0 ? '已计次 ' + state.swLapCount + ' 次' : '点击「计次」记录分段';

      dom.lapsList.textContent = '';
      if (!state.swLaps.length) {
        dom.lapsList.appendChild(el('li', 'dft-laps-empty', '暂无计次记录'));
      } else {
        state.swLaps.forEach(function (lap) {
          var li = el('li', 'dft-lap-item');
          li.append(
            el('span', 'dft-lap-idx', '#' + lap.index),
            el('span', 'dft-lap-delta', '+' + formatClock(lap.deltaMs, true)),
            el('span', 'dft-lap-total', formatClock(lap.totalMs, true))
          );
          dom.lapsList.appendChild(li);
        });
      }
    }

    dom.timeEl.textContent = mainTimeText;
    dom.pillTime.textContent = state.mode === MODES.STOPWATCH
      ? formatClock(state.swElapsedMs, false)
      : mainTimeText;
    dom.pillMeta.textContent = pillMetaText;
    dom.badge.textContent = badgeText;
    dom.subEl.textContent = subText;
    dom.progBar.style.width = progressPct.toFixed(1) + '%';

    dom.startBtn.textContent = state.running ? '暂停' : (state.phase === 'done' ? '再来一次' : '开始');
    dom.lapBtn.disabled = !state.running && state.swElapsedMs <= 0;
  }

  function mount(container) {
    if (state.mounted) return;
    if (typeof document === 'undefined') return;
    buildDOM();
    var target = container || document.body;
    target.appendChild(dom.root);
    document.addEventListener('visibilitychange', handleVisibilityChange);
    state.mounted = true;
    render();
  }

  function open() {
    if (!state.mounted) mount();
    state.isOpen = true;
    render();
  }

  function close() {
    state.isOpen = false;
    render();
  }

  function toggle() {
    if (!state.mounted) mount();
    state.isOpen = !state.isOpen;
    render();
  }

  function setVisible(visible) {
    if (!state.mounted) {
      if (!visible) return;
      mount();
    }
    if (dom.root) {
      dom.root.hidden = !visible;
      if (!visible && state.running) pauseTimer();
    }
  }

  function setPreset(opts) {
    if (!state.mounted) mount();
    if (typeof opts === 'number') {
      selectMode(MODES.COUNTDOWN);
      applyCountdownSec(opts);
      return;
    }
    if (!opts || typeof opts !== 'object') return;
    if (opts.mode === MODES.HIIT) {
      state.hiitWorkSec = clamp(opts.workSec || state.hiitWorkSec, 5, 600);
      state.hiitRestSec = clamp(opts.restSec !== undefined ? opts.restSec : state.hiitRestSec, 0, 300);
      state.hiitRounds = clamp(opts.rounds || state.hiitRounds, 1, 50);
      if (dom.workInput) dom.workInput.value = String(state.hiitWorkSec);
      if (dom.restInput) dom.restInput.value = String(state.hiitRestSec);
      if (dom.roundInput) dom.roundInput.value = String(state.hiitRounds);
      selectMode(MODES.HIIT);
      resetHiitState();
      render();
    } else if (opts.mode === MODES.STOPWATCH) {
      selectMode(MODES.STOPWATCH);
    } else {
      selectMode(MODES.COUNTDOWN);
      if (opts.seconds) applyCountdownSec(opts.seconds);
    }
  }

  global.DailyFitTimer = {
    mount: mount,
    open: open,
    close: close,
    toggle: toggle,
    setVisible: setVisible,
    setPreset: setPreset
  };
})(typeof window !== 'undefined' ? window : globalThis);
