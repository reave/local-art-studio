// Connects Wallpaper Engine, the settings, the music and the picture.
(function () {
  const canvas = document.getElementById('scene');
  const clock = document.getElementById('clock');
  const gl = canvas.getContext('webgl2', { alpha: false, depth: false, stencil: false, antialias: false });
  if (!gl) { document.body.textContent = 'This wallpaper needs WebGL2.'; return; }

  let props = Settings.defaults();
  let fps = 60;
  let paused = false;
  let scene = null;
  let plate = null;
  let last = 0;
  const music = Core.musicFollower();
  const due = Core.frameLimit();

  function showClock() {
    clock.hidden = !props.clock;
    const text = Core.clockText(new Date(), props.clock24);
    if (clock.textContent !== text) clock.textContent = text;
  }

  // Everything one frame needs comes in here, so a test can draw any moment: __wallpaper.drawAt(0.25)
  function drawAt(t, level = { bass: 0, treble: 0 }) {
    if (!scene) return;
    const amount = props.music / 100;
    scene.draw({
      t, mist: props.mist / 100, light: props.brightness / 100,
      bass: level.bass * amount, treble: level.treble * amount, tint: props.schemecolor.split(' ').map(Number),
    });
  }

  function frame(now) {
    requestAnimationFrame(frame);
    if (paused || !scene || !due(now, fps)) return;
    const dt = (now - last) / 1000;
    last = now;
    drawAt(Core.loopTime(Date.now()), music.level(now, dt));
    showClock();
  }

  function resize() { // the canvas in real screen pixels
    canvas.width = Math.max(1, Math.round(innerWidth * devicePixelRatio));
    canvas.height = Math.max(1, Math.round(innerHeight * devicePixelRatio));
  }

  function start() {
    scene = Scene.build(gl);
    if (plate) scene.setPlate(plate);
  }

  function loadPlate(url) { // your painting; the build puts it in window.PLATE
    if (!url) return;
    const img = new Image();
    img.onload = () => { plate = img; if (scene) scene.setPlate(img); };
    img.src = url;
  }

  let timer = 0;
  addEventListener('resize', () => { clearTimeout(timer); timer = setTimeout(resize, 150); });
  canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); scene = null; });
  canvas.addEventListener('webglcontextrestored', start);

  window.wallpaperPropertyListener = {
    applyUserProperties(changes) { props = Settings.merge(props, changes); showClock(); },
    applyGeneralProperties(changes) { if (changes.fps) fps = Number(changes.fps) || 60; },
    setPaused(v) { paused = v; },
  };
  if (window.wallpaperRegisterAudioListener) {
    window.wallpaperRegisterAudioListener((packet) => music.hear(packet, performance.now()));
  }
  window.__wallpaper = { drawAt, get props() { return props; }, get ready() { return Boolean(scene); } };

  resize();
  start();
  showClock();
  loadPlate(window.PLATE);
  requestAnimationFrame(frame);
})();
