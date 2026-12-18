#version 440
// Glass panel in one pass: rounded fill with a top sheen, scan lines with a
// travelling band, a thin border and an outer glow. All colours come from
// theme tokens via uniforms; output is premultiplied alpha.

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 itemSize;      // px
    float margin;       // px of glow space around the panel
    float radius;       // corner radius, px
    float time;         // seconds
    float dpr;          // device pixel ratio, for 1-device-pixel antialiasing
    vec4 fillColor;
    float fillAlpha;
    vec4 borderColor;
    vec4 glowColor;
    float glowStrength; // 0..1
    float glowSize;     // px falloff
    vec4 lineColor;
    float lineAlpha;
    float lineSpacing;  // px between scan lines
    float bandSpeed;    // px per second
    float highlight;    // sheen strength at the top
};

float sdRoundBox(vec2 p, vec2 halfSize, float r) {
    vec2 q = abs(p) - halfSize + vec2(r);
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}

vec4 over(vec4 top, vec4 bottom) {
    return top + bottom * (1.0 - top.a);
}

void main() {
    vec2 px = qt_TexCoord0 * itemSize;
    vec2 halfSize = max(itemSize * 0.5 - vec2(margin), vec2(1.0));
    float r = min(radius, min(halfSize.x, halfSize.y));
    float d = sdRoundBox(px - itemSize * 0.5, halfSize, r);
    float aa = 1.0 / max(dpr, 1.0);
    float inside = 1.0 - smoothstep(-aa, aa, d);

    // 0 at the top edge of the panel, 1 at the bottom
    float v = clamp((px.y - margin) / max(itemSize.y - 2.0 * margin, 1.0), 0.0, 1.0);

    // Outer glow, outside the panel only
    float glow = glowStrength * exp(-max(d, 0.0) / max(glowSize, 0.5)) * (1.0 - inside);
    vec4 c = vec4(glowColor.rgb, 1.0) * glow;

    // Glass fill with a soft sheen near the top
    vec3 fill = fillColor.rgb + vec3(highlight * (1.0 - smoothstep(0.0, 0.4, v)));
    c = over(vec4(fill, 1.0) * fillAlpha * inside, c);

    // Scan lines (one device-thin line every lineSpacing px) and a travelling band
    float line = 1.0 - smoothstep(0.0, 1.0, mod(px.y, lineSpacing));
    float travel = mod(time * bandSpeed, itemSize.y + 240.0) - 120.0;
    float band = exp(-pow((px.y - travel) / 70.0, 2.0));
    float lines = clamp(lineAlpha * (line + 1.6 * band), 0.0, 1.0) * inside;
    c = over(vec4(lineColor.rgb, 1.0) * lines, c);

    // Border: a thin stroke on the edge, brighter towards the top
    float stroke = 1.0 - smoothstep(0.5, 0.5 + 1.5 * aa, abs(d + 0.5));
    float borderA = stroke * (0.35 + 0.5 * (1.0 - v));
    c = over(vec4(borderColor.rgb, 1.0) * borderA, c);

    fragColor = clamp(c, 0.0, 1.0) * qt_Opacity;
}
