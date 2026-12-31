// Same 40 floats, authored canvas, tessellation and material numbers as stage.metal.
diagnostic(off, derivative_uniformity);
struct P {
    loc: vec4f, rot: vec4f, mat: vec4f, col: vec4f, uv: vec4f,
    key: vec4f, cut: vec4f, fx: vec4f, refl: vec4f, tail: vec4f,
}
struct O {
    @builtin(position) pos: vec4f, @location(0) uv: vec2f, @location(1) n: vec3f,
}
@group(0) @binding(0) var<uniform> p: P;
@group(0) @binding(1) var tex: texture_2d<f32>;
@group(0) @binding(2) var smp: sampler;

const corners = array(vec2f(0,0),vec2f(1,0),vec2f(1,1),vec2f(0,0),vec2f(1,1),vec2f(0,1));
fn rot(x: vec2f, v: f32) -> vec2f {
    let q = cos(v);
    let r = sin(v);
    return vec2f(x.x*q-x.y*r, x.y*q+x.x*r);
}
fn turn(u: vec3f) -> vec3f {
    let a = vec3f(u.x,rot(u.yz,p.rot.x));
    let b = rot(a.xz,p.rot.y);
    return vec3f(rot(vec2f(b.x,a.y),p.mat.x),b.y);
}
@vertex fn pose(@builtin(vertex_index) id: u32) -> O {
    var uv = corners[id%6u];
    if abs(p.rot.z)+abs(p.rot.w)>0 {
        uv = (uv+vec2f(f32((id/6u)%48u),f32(id/288u)))/vec2f(48,6);
    }
    var v = (uv-vec2f(.5))*p.loc.zw;
    var z = 0.;
    var theta = (uv.x-.5)*p.rot.z;
    if abs(p.rot.z)>.0001 {
        let r = p.loc.z/p.rot.z;
        z += r*(1.-cos(theta));
        v.x = r*sin(theta);
    }
    if abs(p.rot.w)>.001 {
        let t = uv.x*5+p.fx.w;
        z += sin(t)*p.rot.w;
        v.y += cos(t)*p.rot.w*.25;
        theta += cos(t)*5*p.rot.w/p.loc.z;
    }
    let u = turn(vec3f(v,z));
    let n = turn(vec3f(sin(theta),0,-cos(theta)));
    let d = 1.+u.z/p.mat.y;
    let xy = (p.loc.xy+u.xy-vec2f(540,960))/vec2f(540,-960);
    return O(vec4f(xy,.5*d,d),uv,n);
}
fn noise(v: vec2f) -> f32 {
    return fract(52.982*fract(dot(v,vec2f(.06711056,.00583715))));
}
fn box(q: vec2f, s: vec2f, r: f32) -> f32 {
    let a = abs(q)-(s-vec2f(r));
    return min(max(a.x,a.y),0.)+length(max(a,vec2f(0)))-r;
}
fn fall(x: f32) -> f32 { return exp2(-x*x); }

@fragment fn paint(a: O) -> @location(0) vec4f {
    let wh = p.loc.zw;
    let uv = a.uv;
    let q = uv-vec2f(.5);
    let xy = q*wh;
    let t = p.fx.w;
    let st = uv*p.uv.zw+p.uv.xy;
    let tint = p.col.rgb;
    let A = p.col.w;
    let m = i32(p.mat.z+.1);
    let d = box(xy,wh*.5,p.mat.w);
    if m==1 {
        let v = q*vec2f(1,1.78);
        let lamp = p.key.xy+vec2f(.085*sin(t*.82),.063*cos(t*1.04));
        let r = length((v-lamp)*vec2f(1.,1.06));
        let g = fall(r*1.32);
        let halo = fall(length((v+lamp*.63)*vec2f(.95,1.33))*1.73);
        let s = (v.x*.88+v.y*.37)-.37*sin(t*.49);
        var c = mix(tint,p.refl.xyz,g)+p.tail.xyz*halo;
        c += vec3f(p.key.z*(.32*fall((s-.31)*6.)+.36*fall((s+.11)*12.)+.16*fall((s+.55)*16.)));
        c *= 1.-p.key.w*length(v);
        c += vec3f((noise(a.pos.xy+vec2f(t*100.))-.5)*.009+(noise(a.pos.xy)-.5)*.012);
        return vec4f(c,A);
    }
    if m==2 {
        let b = box(xy,wh*.5-p.key.yy*1.67,p.mat.w);
        let shadow = exp2(-max(0.,b)*max(0.,b)/max(1.,p.key.y*p.key.y*.68));
        return vec4f(tint,A*shadow);
    }
    let e = select(clamp(-d/max(.84,fwidth(d)),0.,1.),1.,p.mat.w<=0);
    if m==3 { return vec4f(tint,A*e); }
    if m==10 {
        let v = rot(uv*wh-p.key.xy,p.key.w)/max(p.key.z,1.);
        let rad = dot(v*vec2f(.91,1.13),v*vec2f(.91,1.13));
        let illum = exp2(-1.15*rad);
        let slat = cos(v.x*10.+.62*v.y+p.tail.y);
        let penumbra = .10+.23*min(1.,abs(v.y));
        let window = mix(1.,smoothstep(-penumbra,penumbra,slat),clamp(p.tail.x,0.,1.));
        let key = clamp(illum*p.tail.z*window,0.,1.);
        let fill = p.refl.w*(1.-illum)*(1.-key);
        let total = key+fill;
        return vec4f((tint*key+p.refl.xyz*fill)/max(.00001,total),total);
    }
    if m==11 {
        let ring = 1.-smoothstep(0.,max(.1,p.key.x),max(0.,-d));
        let n = normalize(q*wh+vec2f(.00001));
        let bend = n*ring*p.key.y+q*dot(q,q)*p.key.y;
        let pos = clamp(uv-bend,vec2f(.001),vec2f(.999))*p.uv.zw+p.uv.xy;
        var texel = textureSample(tex,smp,pos);
        if p.key.w>.01 {
            for(var j=0;j<8;j++) {
                let angle = 2.39996*f32(j);
                let dxy = vec2f(cos(angle),sin(angle))*sqrt((f32(j)+1.)/8.)*p.key.w/wh;
                texel += textureSample(tex,smp,pos+dxy*p.uv.zw);
            }
            texel /= 9.;
        }
        let beam = dot(q,vec2f(.91,.36))-p.key.z;
        let spec = .12*fall(beam*7.)+.085*fall((beam-.12)*58.);
        let gloss = .04+.51*pow(max(dot(n,vec2f(-.71,-.704)),0.),3.);
        let c = texel.rgb*tint*(1.-.31*ring)+vec3f(spec+ring*gloss);
        return vec4f(c,e*texel.a*A);
    }
    if m==7 {
        let g = smoothstep(p.key.z,p.key.w,dot(p.key.xy,uv));
        return vec4f(tint,A*g*e);
    }
    if m==8 {
        let g = 1.-smoothstep(p.key.y,p.key.y+1.2,-d);
        return vec4f(tint,A*e*g);
    }
    if uv.x<p.cut.x || uv.x>p.cut.z || uv.y<p.cut.y || uv.y>p.cut.w { discard; }
    let blur = p.key.x;
    var l = textureSample(tex,smp,st);
    if blur>.15 {
        let b = blur*p.uv.zw/wh;
        let h = vec2f(cos(p.fx.z),sin(p.fx.z));
        for(var j=1;j<=12;j++) {
            let theta = f32(j)*2.39996;
            let delta = select(vec2f(sin(theta),cos(theta))*sqrt(f32(j)/12.),
                               h*((f32(j)-6.5)/6.),p.fx.y>0.5);
            l += textureSample(tex,smp,st+delta*b);
        }
        l *= 1./13.;
    }
    var c = l.rgb*tint;
    var alpha = l.a;
    if m==4 {
        let N = l.rg*2.-vec2f(1);
        let v = normalize(vec3f(N,1.02-max(abs(N.x),abs(N.y))*.68));
        let light = dot(v,normalize(vec3f(-.45,-.73,.38)));
        let k = st.x*.79+st.y*.65+.32*N.x+.18*N.y+.18*sin(t*1.82);
        let gleam = fall((k-.58)*8.8)+.33*fall((k-1.)*23.)+.83*fall((k-.239)*29.);
        let glint = fall((k-.845)*171.)+.48*fall((k-.316)*176.);
        let base = tint*(.63+.25*light+.10*cos(k*21.)+.18*(1.-st.y));
        c = base+(.22+1.4*length(N))*mix(tint,vec3f(1),.68)*gleam+vec3f(glint*(.16+v.x*v.x));
        c += vec3f(max(0.,1.-l.b*9.)*.39);
        c += vec3f(noise(a.pos.xy)*.016);
    } else if m==5 {
        let g = dot(l.rgb,vec3f(.21,.72,.07));
        c = mix(l.rgb,mix(p.refl.xyz,tint,pow(max(0.,g),.82)),p.refl.w);
    } else if m==6 {
        alpha *= pow(1.-clamp(.5+dot(q,p.refl.xy),0.,1.),1.64);
    } else if m==9 {
        let v = st-vec2f(.5);
        let rr = length(v);
        c = textureSample(tex,smp,vec2f(.5)+v*(1.+rr*rr*p.tail.w)).rgb*tint;
    }
    let spec = p.key.z;
    if spec>.001 {
        let refl = uv.x*.86-uv.y*.32+dot(a.n,vec3f(.71,.43,.4))+.5+sin(t*.833)*.61;
        let sun = vec3f(.95,.987,1);
        c += vec3f(spec*(fall(refl*4.5)*.106+fall((refl-.21)*60.)*.041+fall((refl+.19)*16.)*.06));
        let rz = max(.0,-d);
        let light = .95-.73*uv.y+.07*sin(uv.x*12.);
        c = mix(c,sun,clamp(spec*light*fall((rz-1.3)/1.36),0.,.93));
        c += vec3f(spec*.025*fall((rz-2.)*.08));
        c *= 1.-spec*.39*fall((rz-6.)*.314);
    }
    if p.fx.x!=0 { c *= 1.-p.fx.x*dot(q,q); }
    if p.key.w>0 { alpha *= smoothstep(0.,p.key.w,uv.y)*smoothstep(0.,p.key.w,1.-uv.y); }
    if p.tail.w!=0 && m==0 {
        let s = uv.x*.817+uv.y*.183;
        let cut = abs(p.tail.w);
        let edge = smoothstep(cut-.021,cut+.022,s);
        alpha *= select(edge,1.-edge,p.tail.w>0);
    }
    return vec4f(c,e*alpha*A);
}
