// The picture: one shader over the whole screen. `t` runs 0..1 every loop, so use whole numbers of cycles.
(function (root) {
  const VERT = `#version 300 es
  void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0, 1); }`;

  const FRAG = `#version 300 es
  precision highp float;
  uniform vec2 size; uniform float t, mist, light, bass, treble; uniform vec3 tint;
  uniform sampler2D plate; uniform vec2 plateSize;
  out vec4 color;
  const float TAU = 6.2831853;
  float hash(vec2 p) { p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
  float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + 1.0), f.x), f.y);
  }
  float fbm(vec2 p) { float s = 0.0, a = 0.5; for (int i = 0; i < 5; i++) { s += a * noise(p); p = p * 2.03 + 17.0; a *= 0.5; } return s; }
  float ridgeTop(float x, float k) {
    return 0.50 - k * 0.115 + (fbm(vec2(x * (1.1 + k * 0.7) + k * 31.7, k * 9.1)) - 0.5) * (0.24 - 0.03 * k);
  }

  vec3 valley(vec2 uv, float aspect, float px) {
    vec2 p = vec2(uv.x * aspect, uv.y);
    vec3 sky = mix(tint * 1.25 + vec3(0.10, 0.07, 0.05), tint * 0.16, smoothstep(0.25, 1.0, uv.y));
    // stars: one per cell at most, each twinkling a whole number of times per loop
    vec2 cell = floor(p * 70.0), in_ = fract(p * 70.0) - 0.5;
    float r = hash(cell);
    vec2 off = (vec2(hash(cell + 3.1), hash(cell + 7.7)) - 0.5) * 0.6;
    float twinkle = 0.7 + 0.3 * sin(TAU * (floor(r * 900.0) * 0.05 + floor(8.0 + 20.0 * hash(cell + 1.7)) * t));
    sky += step(0.93, r) * smoothstep(0.16, 0.0, length(in_ - off)) * twinkle * smoothstep(0.45, 0.8, uv.y) * vec3(0.8, 0.88, 1.0);
    // moon
    vec2 m = p - vec2(aspect * 0.73, 0.76);
    float d = length(m);
    sky += tint * 0.9 * exp(-d * 5.5) + vec3(0.10, 0.09, 0.08) * exp(-d * 14.0);
    vec3 face = vec3(0.96, 0.92, 0.82) * (0.72 + 0.28 * smoothstep(0.25, 0.65, fbm(m * 38.0 + 3.0)));
    sky = mix(sky, face, smoothstep(0.052 + px, 0.052 - px, d));
    vec3 col = sky;
    // four ridges, far to near, with a band of mist in front of each
    for (int i = 0; i < 4; i++) {
      float k = float(i), near = k / 3.0;
      float top = ridgeTop(p.x, k);
      vec3 rock = mix(tint * 0.62 + 0.05, tint * 0.07 + 0.008, near);
      float inside = smoothstep(top + px, top - px, uv.y);
      col = mix(col, rock, inside);
      if (i == 3) { // a village on the nearest slope
        float house = floor(p.x * 46.0); // each column of windows hangs from one height, so they stay square
        vec2 g = vec2(p.x * 46.0, (ridgeTop((house + 0.5) / 46.0, k) - uv.y) * 60.0), id = floor(g), f = fract(g);
        float there = step(0.80, hash(id + 5.3)) * step(1.0, id.y) * step(id.y, 4.0) * smoothstep(0.42, 0.62, noise(vec2(house * 0.05, 4.0)));
        float window = there * smoothstep(0.24, 0.30, f.x) * smoothstep(0.70, 0.64, f.x) * smoothstep(0.24, 0.30, f.y) * smoothstep(0.76, 0.70, f.y);
        float mine = hash(id + 9.0) < 0.5 ? bass : treble;
        col += vec3(1.0, 0.66, 0.30) * window * inside * (0.55 + 0.75 * mine);
      }
      float drift = 0.35 * sin(TAU * (t * (1.0 + mod(k, 2.0)) + k * 0.23));
      float bank = fbm(vec2(p.x * 1.5 + drift + k * 5.0, uv.y * 6.0 + k * 3.0));
      float band = exp(-pow((uv.y - (top - 0.07)) * 9.0, 2.0));
      col = mix(col, tint * 0.85 + 0.10, band * smoothstep(0.30, 0.75, bank) * mist * (0.55 - 0.30 * near));
    }
    return col;
  }

  void main() {
    vec2 uv = gl_FragCoord.xy / size;
    float aspect = size.x / size.y;
    vec3 col;
    if (plateSize.x > 0.0) { // your own painting, filling the screen
      float pa = plateSize.x / plateSize.y;
      vec2 fit = aspect > pa ? vec2(1.0, pa / aspect) : vec2(aspect / pa, 1.0);
      vec2 q = (uv - 0.5) * fit + 0.5;
      col = texture(plate, vec2(q.x, 1.0 - q.y)).rgb;
      float bank = fbm(vec2(uv.x * aspect * 1.5 + 0.35 * sin(TAU * t), uv.y * 5.0));
      col = mix(col, tint * 0.85 + 0.10, smoothstep(0.45, 0.0, uv.y) * smoothstep(0.35, 0.8, bank) * mist * 0.35);
      col *= 1.0 + 0.08 * bass;
    } else {
      col = valley(uv, aspect, 1.5 / size.y);
    }
    col *= light;
    col += (hash(gl_FragCoord.xy + 0.5) - 0.5) / 255.0; // dither: no bands in the dark sky
    color = vec4(col, 1.0);
  }`;

  function build(gl) {
    const program = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]]) {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS) && !gl.isContextLost()) throw new Error(gl.getShaderInfoLog(s));
      gl.attachShader(program, s);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(gl.getProgramInfoLog(program));
    gl.useProgram(program);
    gl.bindVertexArray(gl.createVertexArray());
    const at = Object.fromEntries(['size', 't', 'mist', 'light', 'bass', 'treble', 'tint', 'plate', 'plateSize']
      .map((n) => [n, gl.getUniformLocation(program, n)]));
    let plate = [0, 0];

    return {
      setPlate(image) {
        gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, image);
        gl.generateMipmap(gl.TEXTURE_2D);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        plate = [image.naturalWidth || image.width, image.naturalHeight || image.height];
      },
      draw(v) {
        const { width, height } = gl.canvas;
        gl.viewport(0, 0, width, height);
        gl.uniform2f(at.size, width, height);
        gl.uniform2f(at.plateSize, plate[0], plate[1]);
        for (const n of ['t', 'mist', 'light', 'bass', 'treble']) gl.uniform1f(at[n], v[n]);
        gl.uniform3fv(at.tint, v.tint);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
      },
    };
  }

  root.Scene = { build };
})(globalThis);
