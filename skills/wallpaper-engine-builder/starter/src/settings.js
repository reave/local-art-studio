// The settings users see. tools/build.mjs turns this list into project.json, so a setting is written once.
(function (root) {
  const TITLE = 'Starter wallpaper';
  const SETTINGS = {
    schemecolor: { text: 'ui_browse_properties_scheme_color', type: 'color', value: '0.16 0.24 0.46' },
    brightness: { text: 'Brightness (%)', type: 'slider', min: 40, max: 140, value: 100 },
    mist: { text: 'Mist (%)', type: 'slider', min: 0, max: 100, value: 60 },
    music: { text: 'React to music (%)', type: 'slider', min: 0, max: 100, value: 70 },
    clock: { text: 'Clock', type: 'bool', value: true },
    clock24: { text: '24-hour clock', type: 'bool', value: false, condition: 'clock.value == true' },
  };

  function defaults() {
    return Object.fromEntries(Object.entries(SETTINGS).map(([k, s]) => [k, s.value]));
  }

  // Wallpaper Engine sends only what changed, as { key: { value } }. Unknown keys and bad values are ignored.
  function merge(current, changes) {
    const next = { ...current };
    for (const [key, change] of Object.entries(changes || {})) {
      const s = SETTINGS[key];
      if (!s || !change || change.value === undefined) continue;
      if (s.type === 'slider') {
        const n = Number(change.value);
        if (Number.isFinite(n)) next[key] = Math.min(s.max, Math.max(s.min, n));
      } else if (s.type === 'bool') {
        next[key] = change.value === true || change.value === 'true';
      } else if (s.type === 'color') {
        const rgb = String(change.value).trim().split(/\s+/).map(Number);
        if (rgb.length === 3 && rgb.every((v) => v >= 0 && v <= 1)) next[key] = rgb.join(' ');
      }
    }
    return next;
  }

  function projectJson() {
    const properties = {};
    Object.entries(SETTINGS).forEach(([key, s], order) => { properties[key] = { order, ...s }; });
    return {
      file: 'index.html', type: 'web', title: TITLE, description: '',
      general: { supportsaudioprocessing: true, properties },
    };
  }

  root.Settings = { TITLE, SETTINGS, defaults, merge, projectJson };
})(globalThis);
