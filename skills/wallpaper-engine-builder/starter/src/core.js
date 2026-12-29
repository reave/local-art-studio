// The sums behind the picture. No page, no GPU: test/core.test.mjs runs this file as it is.
(function (root) {
  const LOOP_MS = 120000;

  // 0..1 through the loop, from the PC's clock: two screens, a reload or a pause all stay in step.
  const loopTime = (nowMs) => (nowMs % LOOP_MS) / LOOP_MS;

  // Says whether to draw this frame, so the wallpaper keeps to the fps set in Wallpaper Engine.
  function frameLimit() {
    let next = 0;
    return (nowMs, fps) => {
      const step = 1000 / Math.max(1, fps || 60);
      if (nowMs < next - 1) return false;
      next += step;
      if (next < nowMs) next = nowMs + step; // after a stall, don't draw a burst to catch up
      return true;
    };
  }

  // Follows the music. Wallpaper Engine sends 128 numbers about 30 times a second: 0-63 left, 64-127 right, bass first.
  // `level` turns them into a smooth 0..1 for bass and for treble. A quiet song still counts as loud, because each band
  // is measured against its own recent peak; silence stays 0.
  function musicFollower() {
    const target = { bass: 0, treble: 0 };
    const peak = { bass: 0.01, treble: 0.01 };
    const now = { bass: 0, treble: 0 };
    let heard = -Infinity;
    const mean = (a, from, to) => {
      let sum = 0;
      for (let i = from; i < to; i++) sum += (Number(a[i]) || 0) + (Number(a[i + 64]) || 0);
      return sum / (2 * (to - from));
    };
    return {
      hear(packet, nowMs) {
        if (!packet || packet.length < 128) return;
        heard = nowMs;
        for (const [band, from, to] of [['bass', 0, 4], ['treble', 32, 64]]) {
          const v = mean(packet, from, to);
          peak[band] = Math.max(v, peak[band] * 0.997, 0.01);
          target[band] = v < 0.0005 ? 0 : Math.min(1, v / peak[band]);
        }
      },
      level(nowMs, dt) {
        const quiet = nowMs - heard > 500; // the music stopped, or audio is turned off
        const k = 1 - Math.exp(-Math.min(dt, 0.25) * 10);
        for (const band of ['bass', 'treble']) now[band] += ((quiet ? 0 : target[band]) - now[band]) * k;
        return { bass: now.bass, treble: now.treble };
      },
    };
  }

  function clockText(date, h24) {
    const h = date.getHours();
    const m = String(date.getMinutes()).padStart(2, '0');
    return h24 ? `${String(h).padStart(2, '0')}:${m}` : `${h % 12 || 12}:${m}`;
  }

  root.Core = { LOOP_MS, loopTime, frameLimit, musicFollower, clockText };
})(globalThis);
