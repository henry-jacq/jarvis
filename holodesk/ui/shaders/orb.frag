#version 440
// Holographic orb: swirling plasma core, bright rim, outer glow and a rotating
// segmented ring. `level` (audio) swells the core; `listen` (listening) speeds
// the ring and widens the glow. Output is premultiplied alpha.

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float time;     // seconds
    float level;    // 0..1 audio level
    float listen;   // 0 idle .. 1 listening (animated)
    vec4 coreColor;
    vec4 glowColor;
    vec4 ringColor;
};

float hash(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

float noise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x),
               mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x), u.y);
}

float fbm(vec2 p) {
    float v = 0.0;
    float a = 0.5;
    for (int k = 0; k < 4; k++) {
        v += a * noise(p);
        p = p * 2.03 + vec2(1.7, 9.2);
        a *= 0.5;
    }
    return v;
}

void main() {
    vec2 uv = qt_TexCoord0 * 2.0 - 1.0;   // -1..1 across the item
    float r = length(uv);
    float ang = atan(uv.y, uv.x);

    float coreR = 0.58 + 0.07 * level + 0.015 * sin(time * 1.7);

    // Plasma inside the core: domain-warped noise drifting over time
    vec2 q = uv * 2.2;
    vec2 warp = vec2(fbm(q + vec2(time * 0.30, 0.0)), fbm(q + vec2(0.0, -time * 0.25)));
    float plasma = fbm(q + 1.8 * warp + vec2(time * 0.12));
    float core = 1.0 - smoothstep(coreR - 0.03, coreR, r);
    float depth = 1.0 - 0.6 * (r / coreR);
    float inner = core * clamp(0.25 + 0.95 * plasma, 0.0, 1.0) * depth;

    // Bright rim on the core edge
    float rim = exp(-pow((r - coreR) / (0.022 + 0.02 * level), 2.0));

    // Outer glow, faded to zero before the item's edge so no square outline shows
    float glow = exp(-max(r - coreR, 0.0) * (7.0 - 3.0 * listen)) * (1.0 - core) * (0.30 + 0.45 * level + 0.15 * listen);
    glow *= 1.0 - smoothstep(0.72, 0.98, r);

    // Rotating segmented ring just outside the core
    float ringR = coreR + 0.2;
    float segments = step(0.35, fract((ang / 6.2831853) * 12.0 + time * (0.08 + 0.35 * listen)));
    float ring = exp(-pow((r - ringR) / 0.014, 2.0)) * segments * (0.45 + 0.55 * listen);

    vec3 col = coreColor.rgb * inner + glowColor.rgb * (rim + glow) + ringColor.rgb * ring;
    float a = clamp(inner + rim + glow + ring, 0.0, 1.0);
    fragColor = vec4(min(col, vec3(a)), a) * qt_Opacity;
}
