// Interpolate the projected Blender mesh at the output frame's exact phase.
// The two real Cycles renders supply shading, never the silhouette.
struct O {
    @builtin(position) pos: vec4f, @location(0) a: vec2f, @location(1) b: vec2f,
}
@group(0) @binding(0) var<storage,read> poses: array<vec4f>;
@group(0) @binding(1) var<uniform> phase: vec4f;
@group(0) @binding(2) var first: texture_2d<f32>;
@group(0) @binding(3) var last: texture_2d<f32>;
@group(0) @binding(4) var s: sampler;

fn project(p: vec4f, i: u32) -> vec3f {
    let q = vec4f(dot(p,poses[i]),dot(p,poses[i+1]),dot(p,poses[i+2]),dot(p,poses[i+3]));
    return (q.xyz/q.w)*vec3f(.5,-.5,.5)+vec3f(.5);
}
@vertex fn pose(@location(0) v: vec4f) -> O {
    let p = vec4f(v.xyz,1);
    let i = u32(v.w)*4u;
    let a = project(p,i);
    let b = project(p,i+u32(phase.y));
    let q = mix(a,b,phase.x);
    return O(vec4f(q.x*2.-1.,1.-2.*q.y,q.z,1),a.xy,b.xy);
}
@fragment fn paint(u: O) -> @location(0) vec4f {
    let a = textureSample(first,s,u.a);
    let b = textureSample(last,s,u.b);
    let w = vec2f(a.a*(1.-phase.x),b.a*phase.x);
    let c = (a.rgb*w.x+b.rgb*w.y)/max(.0001,w.x+w.y);
    return vec4f(c,smoothstep(.01,.34,w.x+w.y));
}
