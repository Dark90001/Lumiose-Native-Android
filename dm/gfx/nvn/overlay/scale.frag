#version 450
// The game picture's upscaler: bilinear, then contrast-adaptive sharpening at the game frame's own pixel size, so a 720p frame on a 1440p screen keeps its detail
// instead of the soft look of a plain stretch. The sharpening is weaker where the neighbourhood already has hard contrast (it would ring there) and the result is
// held inside the neighbourhood's own range (no bright or dark halos at edges).
// A negative strength (p.tex.z < 0, the menu's Edge smoothing: DM_SCALER_AA, nvn_vk.c / nr_scale.c scale_aa) smooths instead: FXAA-style, the edge's direction found
// from the luma of the four diagonal neighbours and the picture blended along it (not across), so jagged, shimmering edges of grass, fences and hair calm down while
// text keeps its shape. The blend is dropped where it would leave the neighbourhood's range, and -p.tex.z (0.6 light, 1 strong) mixes it with the original
layout(location = 0) in vec2 uv;
layout(location = 0) out vec4 o;
layout(set = 0, binding = 0) uniform sampler2D s;
layout(push_constant) uniform P { vec4 src; vec4 tex; } p;   // (tex.w: the colour, grade)
// The picture's colour (DM_COLOR, ☰ -> Colour): 0 as the game draws it; 1 Vibrant (muted colours lifted more than vivid ones, a touch of contrast: Hisui's grey haze);
//   2 Cinematic (stronger contrast, a slightly warm tone). Free here: the upscaler reads every pixel anyway
vec3 grade(vec3 c, float m) {
    if (m < 0.5) return c;
    float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
    if (m < 1.5) { float sat = max(c.r, max(c.g, c.b)) - min(c.r, min(c.g, c.b)); c = mix(vec3(l), c, 1.0 + 0.35 * (1.0 - sat)); c = (c - 0.5) * 1.06 + 0.5; }
    else { c = (c - 0.5) * 1.12 + 0.5; c = mix(vec3(l), c, 1.08); c *= vec3(1.02, 1.0, 0.97); }
    return clamp(c, 0.0, 1.0);
}
float luma(vec3 c) { return dot(c, vec3(0.299, 0.587, 0.114)); }
vec3 smooth_edges(vec3 c, vec2 t, float a) {
    float lnw = luma(texture(s, uv + vec2(-t.x, -t.y)).rgb), lne = luma(texture(s, uv + vec2(t.x, -t.y)).rgb);
    float lsw = luma(texture(s, uv + vec2(-t.x, t.y)).rgb), lse = luma(texture(s, uv + vec2(t.x, t.y)).rgb), lm = luma(c);
    float lmin = min(lm, min(min(lnw, lne), min(lsw, lse))), lmax = max(lm, max(max(lnw, lne), max(lsw, lse)));
    if (lmax - lmin < max(0.0312, lmax * 0.125)) return c;   // (no edge here: left alone)
    vec2 dir = vec2(-((lnw + lne) - (lsw + lse)), (lnw + lsw) - (lne + lse));
    float reduce = max((lnw + lne + lsw + lse) * 0.03125, 1.0 / 128.0);
    dir = clamp(dir / (min(abs(dir.x), abs(dir.y)) + reduce), vec2(-8.0), vec2(8.0)) * t;
    vec3 ra = 0.5 * (texture(s, uv + dir * (1.0 / 3.0 - 0.5)).rgb + texture(s, uv + dir * (2.0 / 3.0 - 0.5)).rgb);
    vec3 rb = ra * 0.5 + 0.25 * (texture(s, uv - dir * 0.5).rgb + texture(s, uv + dir * 0.5).rgb);
    float lb = luma(rb);
    return mix(c, lb < lmin || lb > lmax ? ra : rb, a);
}
void main() {
    vec2 t = p.tex.xy;
    vec3 c = texture(s, uv).rgb;
    if (p.tex.z < 0.0) { o = vec4(grade(smooth_edges(c, t, min(1.0, -p.tex.z)), p.tex.w), 1.0); return; }
    vec3 n = texture(s, uv + vec2(0.0, -t.y)).rgb, d = texture(s, uv + vec2(0.0, t.y)).rgb;
    vec3 e = texture(s, uv + vec2(t.x, 0.0)).rgb, w = texture(s, uv + vec2(-t.x, 0.0)).rgb;
    vec3 lo = min(c, min(min(n, d), min(e, w))), hi = max(c, max(max(n, d), max(e, w)));
    vec3 room = clamp(min(lo, 1.0 - hi) / max(hi, vec3(1.0 / 1024.0)), 0.0, 1.0);   // how far this neighbourhood is from hard contrast
    vec3 k = sqrt(room) * p.tex.z;
    vec3 r = c + k * (4.0 * c - n - d - e - w) * 0.25;
    o = vec4(grade(clamp(r, lo, hi), p.tex.w), 1.0);
}
