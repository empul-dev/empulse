/* Year in review, WebGL layer: light fields, the 3D ring of days and the posters.
   Everything is a pure function of its arguments, so a frame can be rendered at any time. */
(function () {
    "use strict";

    var FIELD_VS = "#version 300 es\nvoid main(){vec2 p=vec2(gl_VertexID==1?3.:-1.,gl_VertexID==2?3.:-1.);gl_Position=vec4(p,0.,1.);}";

    var FIELD_FS = `#version 300 es
    precision highp float;
    uniform vec2 R; uniform float T, B, P; uniform int M, D; uniform vec2 S; uniform vec3 C[4];
    out vec4 o;
    float hash(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
    float noise(vec2 p){
        vec2 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f);
        return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + 1.), f.x), f.y);
    }
    float fbm(vec2 p){ float v = 0., a = .5; for (int i = 0; i < 5; i++) { v += a * noise(p); p = mat2(1.6, 1.2, -1.2, 1.6) * p + 7.1; a *= .5; } return v; }

    // Three coloured projector beams from above, drifting through smoke.
    vec3 beams(vec2 p){
        vec2 d = p - vec2(0., 1.12);
        float a = atan(d.x, -d.y), r = length(d);
        float smoke = fbm(vec2(p.x * 2.4 + T * .18, p.y * 2.4 + T * .3) + fbm(p * 3. - T * .15) * 1.4);
        vec3 c = vec3(0.);
        for (int i = 0; i < 3; i++) {
            float k = float(i) - 1.;
            float centre = k * mix(.02, .34, P) + sin(T * .9 + k * 2.) * .05;
            float beam = pow(smoothstep(.24, .0, abs(a - centre)), 1.6);
            c += C[i + 1] * beam;
        }
        float lamp = exp(-r * 11.);
        return C[0] + c * (.08 + 2.3 * smoke * smoke) * exp(-r * .5) * (1. + .25 * B) + C[2] * exp(-r * 4.5) * 1.3 + mix(C[3], vec3(1.), .5) * lamp * 5.;
    }

    // Light streaks rushing out of the vanishing point.
    vec3 tunnel(vec2 p){
        float r = length(p), a = atan(p.y, p.x) / 6.28318;
        vec3 c = C[0];
        for (int i = 0; i < 4; i++) {
            float n = 40. + float(i) * 26., cell = floor(a * n), f = abs(fract(a * n) - .5) * 2.;
            float h = hash(vec2(cell + n, float(i) * 3.7 + 1.));
            float z = .22 / max(r, .02) + P * (3. + 5. * h) + h * 17.;
            float dash = smoothstep(.62, 1., fract(z)) * step(.35, h);
            c += C[1 + int(h * 37.) % 3] * dash * smoothstep(1., .25, f) * smoothstep(.12, .75, r) * 1.9;
        }
        return c + C[1] * .22 * smoothstep(.1, 1.1, r) * (1. + B);
    }

    // Slow silk, kept dark so text stays readable.
    vec3 silk(vec2 p){
        vec2 q = vec2(fbm(p * 1.3 + T * .06), fbm(p * 1.3 + 5.2 - T * .05));
        float f = noise(p * .9 + q * 2.2) * .7 + q.y * .3;
        float fold = pow(.5 + .5 * sin(f * 9. + T * .3), 3.);
        return C[0] + C[1] * smoothstep(.3, .8, f) * .5 + mix(C[1], C[2], smoothstep(.3, .75, q.x)) * fold * .6;
    }

    vec3 rays(vec2 p){
        p.y -= .06;
        float a = atan(p.y, p.x), r = length(p);
        a += T * .06;
        vec2 turn = vec2(cos(a), sin(a));   // sampled on a circle, so there is no seam
        float s = noise(turn * 5. + T * .25) * noise(turn * 11. - T * .2);
        return C[0] + mix(C[1], C[2], s * 2.2) * (s * 2.6 + .12) * (1.1 - r * .55) * (1. + .3 * B) + C[2] * exp(-r * 3.) * .55;
    }

    // The sky above the skyline of hours. D is the daypart, S the place of its sun or moon.
    vec3 sky(vec2 p){
        float h = clamp((p.y + .28) / .7, 0., 1.);
        vec2 d = p - S + vec2(0., .32 * (1. - P)); float r = length(d);
        vec2 g = p * 46.; float star = hash(floor(g));
        float stars = step(.95, star) * smoothstep(.1, .02, length(fract(g) - .5)) * (.55 + .45 * sin(T * 3. + star * 900.));
        float bands = smoothstep(.45, .8, noise(vec2(p.x * 2.6 + T * .05, p.y * 17.)));
        if (D == 0) {
            float moon = smoothstep(.062, .059, r) * smoothstep(.052, .058, length(d - vec2(.026, .014)));
            vec3 c = mix(C[1] * .75, C[0], smoothstep(0., .7, h)) + C[2] * .5 * exp(-h * 7.) + stars * h * 1.6;
            return c + C[1] * exp(-r * 9.) * .9 + mix(C[3], vec3(1.), .75) * moon * 3.;
        }
        if (D == 1) {
            vec3 c = mix(C[2] * 1.1, C[1] * .6, smoothstep(0., .4, h)); c = mix(c, C[0], smoothstep(.35, .85, h));
            c += C[3] * bands * .35 * (1. - h);
            return c + C[2] * exp(-r * 6.) * 1.1 + mix(C[3], vec3(1.), .4) * smoothstep(.105, .1, r) * 2.5;
        }
        if (D == 2) {
            float ray = pow(.5 + .5 * sin(atan(d.y, d.x) * 14. + T * .5), 3.);
            vec3 c = mix(C[1] * 1.1, C[0] * 1.6, smoothstep(0., .85, h));
            c += vec3(1.) * smoothstep(.5, .85, fbm(vec2(p.x * 3. + T * .06, p.y * 7.))) * .3 * (1. - h);
            return c + C[2] * (ray * exp(-r * 5.5) * .9 + exp(-r * 9.) * .8) + mix(C[2], vec3(1.), .35) * smoothstep(.072, .068, r) * 3.;
        }
        // A huge evening sun, cut into slats towards the horizon.
        float slats = d.y > .02 ? 1. : smoothstep(-.06, .06, fract(d.y * 24. + T * .12) - (.02 - d.y) * 4.2);
        vec3 c = mix(C[1] * .8, C[0], smoothstep(0., .75, h)) + stars * smoothstep(.55, .9, h) + C[1] * bands * .2 * (1. - h);
        return mix(c + C[1] * exp(-r * 5.) * .8, mix(C[1] * 1.6, C[2] * 2.4, smoothstep(-.15, .12, d.y)), smoothstep(.152, .149, r) * slats);
    }

    void main(){
        vec2 p = (gl_FragCoord.xy - .5 * R) / R.y * 2. * .5;
        vec3 c = M == 1 ? beams(p + vec2(0., .5)) : M == 2 ? tunnel(p) : M == 3 ? silk(p * 2.) : M == 4 ? rays(p) : M == 5 ? sky(p)
            : C[0] + C[1] * .1 * exp(-dot(p, p) * 5.);
        c = 1. - exp(-c * 1.25);
        o = vec4(c + (hash(gl_FragCoord.xy + fract(T) * 91.) - .5) * .018, 1.);
    }`;

    var DAY_VS = `#version 300 es
    layout(location=0) in vec3 v; layout(location=1) in vec3 n; layout(location=2) in vec2 day;
    uniform mat4 VP; uniform float G, F; out vec3 N; out float Y, D, A;
    void main(){
        float a = day.x * 6.28318, grow = clamp((G - day.x) * 5., 0., 1.);
        grow = 1. - pow(1. - grow, 3.);
        float h = (.03 + day.y * 1.9) * grow;
        vec3 q = vec3(v.x * .019, v.y * h * F, 3. + v.z * .32);
        mat3 r = mat3(cos(a), 0., sin(a), 0., 1., 0., -sin(a), 0., cos(a));
        vec3 w = r * q; N = r * n; Y = v.y * day.y; A = day.y;
        gl_Position = VP * vec4(w, 1.); D = gl_Position.w;
    }`;
    var DAY_FS = `#version 300 es
    precision highp float;
    in vec3 N; in float Y, D, A; uniform vec3 C[4]; uniform float K; out vec4 o;
    void main(){
        vec3 c = mix(C[1], C[2], smoothstep(0., .6, Y)); c = mix(c, C[3], smoothstep(.6, 1., Y));
        c *= .45 + .55 * abs(dot(normalize(N), normalize(vec3(.4, .9, .5))));
        o = vec4(mix(C[0], c, exp(-max(D - 4., 0.) * .035) * K), 1.);
    }`;

    var CARD_VS = `#version 300 es
    uniform mat4 VP; uniform vec2 S; out vec2 U;
    void main(){ vec2 p = vec2(gl_VertexID & 1, gl_VertexID >> 1); U = vec2(p.x, 1. - p.y); gl_Position = VP * vec4((p - .5) * S, 0., 1.); }`;
    var CARD_FS = `#version 300 es
    precision highp float;
    in vec2 U; uniform sampler2D X; uniform vec3 C[4]; uniform float K, W; out vec4 o;
    void main(){
        vec3 c = gl_FrontFacing ? texture(X, U).rgb : mix(C[1], C[2], U.y);
        c += smoothstep(.16, 0., abs(U.x + U.y * .35 - W)) * .38;
        o = vec4(mix(C[0], c, K), 1.);
    }`;

    function mul(a, b) {
        var o = new Float32Array(16);
        for (var c = 0; c < 4; c++) for (var r = 0; r < 4; r++) for (var k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k];
        return o;
    }
    function perspective(fovy, aspect, near, far) {
        var f = 1 / Math.tan(fovy / 2);
        return new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, 2 * far * near / (near - far), 0]);
    }
    function orbit(yaw, pitch, dist, height) {
        var cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
        return mul(new Float32Array([cy, sp * sy, -cp * sy, 0, 0, cp, sp, 0, sy, -sp * cy, cp * cy, 0, 0, 0, -dist, 1]),
            new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, -height, 0, 1]));
    }
    function place(x, y, z, yaw, tilt) {
        var c = Math.cos(yaw), s = Math.sin(yaw), ct = Math.cos(tilt), st = Math.sin(tilt);
        return new Float32Array([c * ct, st, -s * ct, 0, -c * st, ct, s * st, 0, s, 0, c, 0, x, y, z, 1]);
    }

    function cube() {
        var out = [];
        [[0, 0, 1], [0, 0, -1], [1, 0, 0], [-1, 0, 0], [0, 1, 0]].forEach(function (n) {
            var u = n[1] ? [1, 0, 0] : [n[2], 0, -n[0]], v = n[1] ? [0, 0, -1] : [0, 1, 0];
            [[-1, -1], [1, -1], [1, 1], [-1, -1], [1, 1], [-1, 1]].forEach(function (c) {
                var p = [0, 1, 2].map(function (i) { return n[i] + u[i] * c[0] + v[i] * c[1]; });
                out.push(p[0], (p[1] + 1) / 2, p[2], n[0], n[1], n[2]);
            });
        });
        return new Float32Array(out);
    }

    // sky: the daypart (0 night, 1 dawn, 2 day, 3 dusk) and where its sun or moon stands, in pixels.
    // Returns null when the browser has no WebGL 2; the caller then draws plain backgrounds.
    window.createReviewGL = function (width, height, colors, daily, daysInYear, sky) {
        var canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        var gl = canvas.getContext("webgl2", { antialias: true, alpha: false });
        if (!gl) return null;

        function program(vs, fs) {
            var p = gl.createProgram();
            [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]].forEach(function (s) {
                var sh = gl.createShader(s[0]);
                gl.shaderSource(sh, s[1]);
                gl.compileShader(sh);
                if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh));
                gl.attachShader(p, sh);
            });
            gl.linkProgram(p);
            var at = {};
            return { p: p, u: function (n) { return n in at ? at[n] : (at[n] = gl.getUniformLocation(p, n)); } };
        }
        function use(prog) { gl.useProgram(prog.p); gl.uniform3fv(prog.u("C"), palette); }

        var palette = new Float32Array(colors.reduce(function (all, hex) {
            return all.concat([1, 3, 5].map(function (i) { return parseInt(hex.substr(i, 2), 16) / 255; }));
        }, []));
        var field = program(FIELD_VS, FIELD_FS), day = program(DAY_VS, DAY_FS), card = program(CARD_VS, CARD_FS);
        var lens = perspective(0.87, width / height, 0.1, 60);
        var empty = gl.createVertexArray(), bars = gl.createVertexArray();
        var maxDay = Math.max.apply(null, daily) || 1;

        gl.bindVertexArray(bars);
        gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
        gl.bufferData(gl.ARRAY_BUFFER, cube(), gl.STATIC_DRAW);
        [0, 1].forEach(function (i) { gl.enableVertexAttribArray(i); gl.vertexAttribPointer(i, 3, gl.FLOAT, false, 24, i * 12); });
        gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(daily.reduce(function (all, s, i) {
            all.push(i / daysInYear, Math.sqrt(s / maxDay));
            return all;
        }, [])), gl.STATIC_DRAW);
        gl.enableVertexAttribArray(2);
        gl.vertexAttribPointer(2, 2, gl.FLOAT, false, 0, 0);
        gl.vertexAttribDivisor(2, 1);

        return {
            canvas: canvas,
            BEAMS: 1, TUNNEL: 2, SILK: 3, RAYS: 4, SKY: 5, GLOW: 0,

            field: function (mode, t, beat, progress) {
                gl.viewport(0, 0, width, height);
                gl.disable(gl.DEPTH_TEST);
                gl.bindVertexArray(empty);
                use(field);
                gl.uniform2f(field.u("R"), width, height);
                gl.uniform1f(field.u("T"), t);
                gl.uniform1f(field.u("B"), beat);
                gl.uniform1f(field.u("P"), progress);
                gl.uniform1i(field.u("M"), mode);
                gl.uniform1i(field.u("D"), sky.daypart);
                gl.uniform2f(field.u("S"), sky.x / height - width / height / 2, 0.5 - sky.y / height);
                gl.drawArrays(gl.TRIANGLES, 0, 3);
                gl.clear(gl.DEPTH_BUFFER_BIT);
            },

            // One bar per day around a circle, with its reflection. Returns a world-to-canvas projection.
            ring: function (grow, yaw, pitch, dist, lift) {
                var vp = mul(lens, orbit(yaw, pitch, dist, lift));
                gl.enable(gl.DEPTH_TEST);
                gl.bindVertexArray(bars);
                use(day);
                gl.uniformMatrix4fv(day.u("VP"), false, vp);
                gl.uniform1f(day.u("G"), grow);
                [[-0.55, 0.22], [1, 1]].forEach(function (pass) {
                    gl.uniform1f(day.u("F"), pass[0]);
                    gl.uniform1f(day.u("K"), pass[1]);
                    gl.drawArraysInstanced(gl.TRIANGLES, 0, 30, daily.length);
                });
                return function (x, y, z) {
                    var c = [0, 1, 3].map(function (r) { return vp[r] * x + vp[4 + r] * y + vp[8 + r] * z + vp[12 + r]; });
                    return [(c[0] / c[2] + 1) / 2 * width, (1 - c[1] / c[2]) / 2 * height];
                };
            },

            texture: function (source) {
                var tex = gl.createTexture();
                gl.bindTexture(gl.TEXTURE_2D, tex);
                gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source);
                gl.generateMipmap(gl.TEXTURE_2D);
                gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
                gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
                gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
                return tex;
            },

            // A 2:3 poster in space; light is its brightness, sheen the position of the highlight.
            card: function (tex, at, light, sheen) {
                gl.enable(gl.DEPTH_TEST);
                gl.bindVertexArray(empty);
                use(card);
                gl.bindTexture(gl.TEXTURE_2D, tex);
                gl.uniformMatrix4fv(card.u("VP"), false, mul(lens, place(at.x, at.y, at.z, at.yaw || 0, at.tilt || 0)));
                gl.uniform2f(card.u("S"), 2, 3);
                gl.uniform1f(card.u("K"), light);
                gl.uniform1f(card.u("W"), sheen);
                gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
            },

            close: function () {
                var extension = gl.getExtension("WEBGL_lose_context");
                if (extension) extension.loseContext();
            }
        };
    };
})();
