(() => {
  const viewSwitches = [...document.querySelectorAll('[data-analysis-toggle]')];
  if (viewSwitches.length) {
    const storageKey = 'arfsa-questionnaire-visible-sections-v1';
    const valid = new Set(viewSwitches.map(input => input.dataset.analysisToggle));
    let visible = new Set(viewSwitches.filter(input => input.checked).map(input => input.dataset.analysisToggle));
    try {
      const saved = JSON.parse(window.localStorage.getItem(storageKey));
      if (Array.isArray(saved)) visible = new Set(saved.filter(key => valid.has(key)));
    } catch (_error) { /* Keep the default view when storage is unavailable. */ }
    const updateSections = () => {
      viewSwitches.forEach(input => { input.checked = visible.has(input.dataset.analysisToggle); });
      document.querySelectorAll('[data-analysis-panel]').forEach(panel => {
        panel.hidden = !visible.has(panel.dataset.analysisPanel);
      });
    };
    viewSwitches.forEach(input => input.addEventListener('change', () => {
      const key = input.dataset.analysisToggle;
      if (input.checked) visible.add(key); else visible.delete(key);
      updateSections();
      try { window.localStorage.setItem(storageKey, JSON.stringify([...visible])); } catch (_error) { /* Display still works. */ }
    }));
    updateSections();
  }

  const picker = document.querySelector('[data-question-picker]');
  const questionSelect = document.querySelector('[data-question-select]');
  const packageSelect = document.querySelector('[data-package-select]');
  const viewSelect = document.querySelector('[data-question-view]');
  if (picker && questionSelect) {
    questionSelect.addEventListener('change', () => picker.submit());
  }
  if (picker && packageSelect) {
    packageSelect.addEventListener('change', () => {
      if (questionSelect) questionSelect.disabled = true;
      if (viewSelect) viewSelect.value = 'all';
      picker.submit();
    });
  }
  if (picker && viewSelect) {
    viewSelect.addEventListener('change', () => {
      if (questionSelect) questionSelect.disabled = true;
      picker.submit();
    });
  }

  const root = document.querySelector('[data-questionnaire-spider]');
  if (!root) return;
  const source = root.querySelector('[data-spider-data]');
  const canvas = root.querySelector('[data-spider-canvas]');
  const wrap = canvas.closest('.spider-canvas-wrap');
  const empty = root.querySelector('[data-spider-empty]');
  const summary = root.querySelector('[data-spider-axis-summary]');
  const axisButtons = root.querySelector('[data-spider-axis-buttons]');
  const datasetButtons = [...root.querySelectorAll('[data-spider-dataset]')];
  const linesButton = root.querySelector('[data-spider-lines]');
  let data;
  try { data = JSON.parse(source.textContent); } catch (_error) { return; }
  let dataset = 'training';
  let showLines = true;
  let selectedAxis = 0;

  function point(cx, cy, radius, index, count, value) {
    const angle = -Math.PI / 2 + index * Math.PI * 2 / count;
    const distance = radius * Math.max(0, Math.min(100, Number(value))) / 100;
    return [cx + Math.cos(angle) * distance, cy + Math.sin(angle) * distance];
  }

  function polygon(ctx, values, cx, cy, radius, close = true) {
    let started = false;
    values.forEach((value, index) => {
      if (value == null) return;
      const [x, y] = point(cx, cy, radius, index, values.length, value);
      if (!started) { ctx.moveTo(x, y); started = true; } else { ctx.lineTo(x, y); }
    });
    if (close && started && values.every(value => value != null)) ctx.closePath();
  }

  function wrappedLabel(ctx, text, x, y, align) {
    const words = text.split(/\s+/);
    const lines = [];
    let line = '';
    words.forEach(word => {
      const candidate = line ? `${line} ${word}` : word;
      if (ctx.measureText(candidate).width > 92 && line) { lines.push(line); line = word; }
      else line = candidate;
    });
    if (line) lines.push(line);
    ctx.textAlign = align;
    lines.slice(0, 2).forEach((item, index) => ctx.fillText(item, x, y + index * 13));
  }

  function draw() {
    const current = data[dataset];
    const width = Math.max(320, Math.floor(wrap.clientWidth));
    const height = Math.max(430, Math.min(620, Math.floor(width * 0.78)));
    const scale = window.devicePixelRatio || 1;
    canvas.width = width * scale;
    canvas.height = height * scale;
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    const ctx = canvas.getContext('2d');
    ctx.scale(scale, scale);
    ctx.clearRect(0, 0, width, height);
    empty.hidden = Boolean(current.axes.length && current.profiles.length);
    if (!current.axes.length || !current.profiles.length) return;

    const cx = width / 2;
    const cy = height / 2 + 3;
    const radius = Math.min(width * 0.32, height * 0.35);
    const count = current.axes.length;
    ctx.lineJoin = 'round';

    for (let level = 20; level <= 100; level += 20) {
      ctx.beginPath();
      polygon(ctx, Array(count).fill(level), cx, cy, radius);
      ctx.strokeStyle = level === 100 ? '#b8c8c5' : '#dce6e3';
      ctx.lineWidth = level === 100 ? 1.2 : 1;
      ctx.stroke();
    }
    current.axes.forEach((_axis, index) => {
      const [x, y] = point(cx, cy, radius, index, count, 100);
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(x, y);
      ctx.strokeStyle = '#d5e0dd'; ctx.lineWidth = 1; ctx.stroke();
    });

    const p75 = current.summary.map(item => item.p75);
    const p25 = current.summary.map(item => item.p25);
    if (p75.every(value => value != null) && p25.every(value => value != null)) {
      ctx.beginPath();
      polygon(ctx, p75, cx, cy, radius);
      const inner = [...p25].reverse();
      inner.forEach((value, reverseIndex) => {
        const index = count - 1 - reverseIndex;
        const [x, y] = point(cx, cy, radius, index, count, value);
        if (reverseIndex === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.closePath();
      ctx.fillStyle = 'rgba(8, 120, 128, 0.16)';
      ctx.fill('evenodd');
    }

    if (showLines) {
      const lineAlpha = Math.max(0.006, Math.min(0.035, 12 / current.profiles.length));
      const pointAlpha = Math.max(0.01, Math.min(0.05, 18 / current.profiles.length));
      current.profiles.forEach(profile => {
        ctx.beginPath();
        let segmentStarted = false;
        profile.forEach((value, index) => {
          if (value == null) { segmentStarted = false; return; }
          const [x, y] = point(cx, cy, radius, index, count, value);
          if (!segmentStarted) { ctx.moveTo(x, y); segmentStarted = true; }
          else ctx.lineTo(x, y);
        });
        if (profile.every(value => value != null)) ctx.closePath();
        ctx.strokeStyle = `rgba(18, 77, 85, ${lineAlpha})`;
        ctx.lineWidth = 0.8;
        ctx.stroke();
        profile.forEach((value, index) => {
          if (value == null) return;
          const [x, y] = point(cx, cy, radius, index, count, value);
          ctx.beginPath(); ctx.arc(x, y, 1, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(18, 77, 85, ${pointAlpha})`; ctx.fill();
        });
      });
    }

    const medians = current.summary.map(item => item.median);
    if (medians.some(value => value != null)) {
      ctx.beginPath(); polygon(ctx, medians, cx, cy, radius);
      ctx.strokeStyle = '#087880'; ctx.lineWidth = 3; ctx.stroke();
      medians.forEach((value, index) => {
        if (value == null) return;
        const [x, y] = point(cx, cy, radius, index, count, value);
        ctx.beginPath(); ctx.arc(x, y, 3.3, 0, Math.PI * 2);
        ctx.fillStyle = '#087880'; ctx.fill();
      });
    }

    ctx.font = '600 11px system-ui, sans-serif';
    ctx.fillStyle = '#294743';
    current.axes.forEach((axis, index) => {
      const angle = -Math.PI / 2 + index * Math.PI * 2 / count;
      const distance = radius + 22;
      const x = cx + Math.cos(angle) * distance;
      const y = cy + Math.sin(angle) * distance;
      const align = Math.cos(angle) > .25 ? 'left' : Math.cos(angle) < -.25 ? 'right' : 'center';
      wrappedLabel(ctx, axis.label, x, y, align);
    });
  }

  function renderAxisControls() {
    const current = data[dataset];
    axisButtons.innerHTML = '';
    current.axes.forEach((axis, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = axis.label;
      button.classList.toggle('active', index === selectedAxis);
      button.addEventListener('click', () => { selectedAxis = index; renderAxisControls(); renderSummary(); });
      axisButtons.appendChild(button);
    });
    renderSummary();
  }

  function renderSummary() {
    const current = data[dataset];
    const item = current.summary[selectedAxis];
    if (!item) { summary.innerHTML = '<p>No aggregate axis data is available.</p>'; return; }
    summary.innerHTML = `<span>Selected axis</span><h3>${escapeHtml(item.label)}</h3><dl><div><dt>Coverage</dt><dd>${item.count} beneficiaries</dd></div><div><dt>Median</dt><dd>${format(item.median)}</dd></div><div><dt>Middle 50%</dt><dd>${format(item.p25)}–${format(item.p75)}</dd></div></dl>`;
  }

  function format(value) { return value == null ? '—' : `${value}%`; }
  function escapeHtml(value) {
    const node = document.createElement('span'); node.textContent = value; return node.innerHTML;
  }

  datasetButtons.forEach(button => button.addEventListener('click', () => {
    dataset = button.dataset.spiderDataset;
    selectedAxis = 0;
    datasetButtons.forEach(item => item.classList.toggle('active', item === button));
    renderAxisControls(); draw();
  }));
  linesButton.addEventListener('click', () => {
    showLines = !showLines;
    linesButton.classList.toggle('active', showLines);
    linesButton.setAttribute('aria-pressed', String(showLines));
    linesButton.textContent = showLines ? 'Show all lines' : 'Summary only';
    draw();
  });

  renderAxisControls();
  draw();
  const spiderSwitch = viewSwitches.find(input => input.dataset.analysisToggle === 'spider');
  if (spiderSwitch) spiderSwitch.addEventListener('change', () => {
    if (spiderSwitch.checked) window.requestAnimationFrame(draw);
  });
  if ('ResizeObserver' in window) new ResizeObserver(draw).observe(wrap);
  else window.addEventListener('resize', draw);
})();
