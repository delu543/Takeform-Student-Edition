#include <metal_stdlib>
using namespace metal;
struct P{float4 loc;float4 rot;float4 mat;float4 col;float4 uv;float4 key;float4 cut;float4 fx;float4 refl;float4 tail;};
struct O{float4 pos [[position]];float2 uv;float3 n;float s;};
constant float2 corners[]={{0,0},{1,0},{1,1},{0,0},{1,1},{0,1}};
inline float2 rot(float2 x,float v){float q=cos(v),r=sin(v);return float2(x.x*q-x.y*r,x.y*q+x.x*r);}
vertex O pose(uint id[[vertex_id]], constant P& p[[buffer(0)]]){
 float2 uv=corners[id%6];
 if(abs(p.rot.z)+abs(p.rot.w)>0)uv=(uv+float2((id/6)%48,id/(6*48)))/float2(48,6);
 float2 v=(uv-.5)*p.loc.zw;float z=0,theta=(uv.x-.5)*p.rot.z;
 if(abs(p.rot.z)>.0001){float r=p.loc.z/p.rot.z;z+=r*(1.-cos(theta));v.x=r*sin(theta);}
 if(abs(p.rot.w)>.001){float t=uv.x*5+p.fx.w;z+=sin(t)*p.rot.w;v.y+=cos(t)*p.rot.w*.25;theta+=cos(t)*5*p.rot.w/p.loc.z;}
 float3 u=float3(v,z),n=float3(sin(theta),0,-cos(theta));
 u.yz=rot(u.yz,p.rot.x);u.xz=rot(u.xz,p.rot.y);u.xy=rot(u.xy,p.mat.x);
 n.yz=rot(n.yz,p.rot.x);n.xz=rot(n.xz,p.rot.y);n.xy=rot(n.xy,p.mat.x);
 float d=1.+u.z/p.mat.y;float2 xy=(p.loc.xy+u.xy-float2(540,960))/float2(540,-960);
 return {float4(xy,.5*d,d),uv,n,d};
}
inline float noise(float2 v){return fract(52.982*fract(dot(v,float2(.06711056,.00583715))));}
inline float box(float2 q,float2 s,float r){float2 a=abs(q)-(s-r);return min(max(a.x,a.y),0.)+length(max(a,0.))-r;}
inline float fall(float x){return exp2(-x*x);}
constant sampler smp(coord::normalized,filter::linear,mip_filter::linear,address::clamp_to_edge,max_anisotropy(4));
fragment float4 paint(O a[[stage_in]],constant P &p[[buffer(0)]],texture2d<float> tex[[texture(0)]]){
 float2 wh=p.loc.zw,uv=a.uv,xy=(uv-.5)*wh;float t=p.fx.w;float2 st=uv*p.uv.zw+p.uv.xy;
 float3 tint=p.col.rgb;float A=p.col.w;int m=int(p.mat.z+.1);float d=box(xy,wh*.5,p.mat.w);
 if(m==1){
  float2 v=(uv-0.5)*float2(1,1.78);
  float2 lamp=p.key.xy+float2(.085*sin(t*.82),.063*cos(t*1.04));
  float r=length((v-lamp)*float2(1.,1.06));
  float g=fall(r*1.32);
  float halo=fall(length((v+lamp*.63)*float2(.95,1.33))*1.73);
  float s=(v.x*.88+v.y*.37)-.37*sin(t*.49);
  float3 c=mix(tint,p.refl.xyz,g)+p.tail.xyz*halo;
  c+=p.key.z*(.32*fall((s-.31)*6.)+.36*fall((s+.11)*12.)+.16*fall((s+.55)*16.));
  c*=1.-p.key.w*length(v);
  c+=((noise(a.pos.xy+t*100.)-.5)*.009+(noise(a.pos.xy)-.5)*.012);
  return float4(c,A);
 }
 if(m==2){
  float r=p.mat.w;float b=box(xy,wh*.5-p.key.yy*1.67,r);
  float q=exp2(-max(0.,b)*max(0.,b)/max(1.,p.key.y*p.key.y*.68));
  return float4(tint,A*q);
 }
 float e=clamp(-d/max(.84,fwidth(d)),0.,1.);
 if(p.mat.w<=0)e=1;
 if(m==3)return float4(tint,A*e);
 if(m==10){
  float2 v=rot(uv*wh-p.key.xy,p.key.w)/max(p.key.z,1.);
  float rad=dot(v*float2(.91,1.13),v*float2(.91,1.13));
  float illum=exp2(-1.15*rad);
  float slat=cos(v.x*10.+.62*v.y+p.tail.y);
  float penumbra=.10+.23*min(1.,abs(v.y));
  float window=mix(1.,smoothstep(-penumbra,penumbra,slat),clamp(p.tail.x,0.,1.));
  float key=clamp(illum*p.tail.z*window,0.,1.);
  float fill=p.refl.w*(1.-illum)*(1.-key);
  float alpha=key+fill;
  return float4((tint*key+p.refl.xyz*fill)/max(.00001,alpha),alpha);
 }
 if(m==11){
  float2 q=uv-.5;
  float dist=max(0.,-box(xy,wh*.5,p.mat.w));
  float ring=1.-smoothstep(0.,max(.1,p.key.x),dist);
  float2 n=normalize(q*wh+.00001);
  float2 bend=n*ring*p.key.y+q*dot(q,q)*p.key.y;
  float2 pos=clamp(uv-bend,.001,.999)*p.uv.zw+p.uv.xy;
  float4 texel=tex.sample(smp,pos);
  if(p.key.w>.01){
   for(int j=0;j<8;j++){
    float angle=2.39996*j;
    float2 dxy=float2(cos(angle),sin(angle))*sqrt((j+1.)/8.)*p.key.w/wh;
    texel+=tex.sample(smp,pos+dxy*p.uv.zw);
   }
   texel/=9.;
  }
  float beam=dot(q,float2(.91,.36))-p.key.z;
  float spec=.12*fall(beam*7.)+.085*fall((beam-.12)*58.);
  float gloss=.04+.51*pow(max(dot(n,float2(-.71,-.704)),0.),3.);
  float3 c=texel.rgb*tint*(1.-.31*ring)+spec+ring*gloss;
  return float4(c,e*texel.a*A);
 }
 if(m==7){
  float2 grad=p.key.xy;
  float g=smoothstep(p.key.z,p.key.w,dot(grad,uv));
  return float4(tint,A*g*e);
 }
 if(m==8){
  float edge=box(xy,wh*.5,p.mat.w);
  float g=1-smoothstep(p.key.y,p.key.y+1.2,-edge);
  return float4(tint,A*e*g);
 }
 if(uv.x<p.cut.x||uv.x>p.cut.z||uv.y<p.cut.y||uv.y>p.cut.w)discard_fragment();
 float blur=p.key.x;
 float4 l;
 if(blur>.15){
  float2 b=blur*p.uv.zw/wh;
  float2 h=float2(cos(p.fx.z),sin(p.fx.z));
  l=tex.sample(smp,st);
  for(int j=1;j<=12;j++){
   float theta=float(j)*2.39996;
   float2 delta=p.fx.y>0.5?h*((float(j)-6.5)/6.):float2(sin(theta),cos(theta))*sqrt(float(j)/12.);
   l+=tex.sample(smp,st+delta*b);
  }l*=1./13;
 }else l=tex.sample(smp,st);
 float3 c=l.rgb*tint;float alpha=l.a;
 if(m==4){
  // Edge-polished relief. Channels hold two derivatives and distance to the outline.
  float2 N=l.rg*2.-1.;float3 v=normalize(float3(N,1.02-max(abs(N.x),abs(N.y))*.68));
  float light=dot(v,normalize(float3(-.45,-.73,.38)));
  float k=st.x*.79+st.y*.65+.32*N.x+.18*N.y+.18*sin(t*1.82);
  float spec=fall((k-.58)*8.8)+.33*fall((k-1.)*23.)+.83*fall((k-.239)*29.);
  float glint=fall((k-.845)*171.)+.48*fall((k-.316)*176.);
  float3 base=tint*(.63+.25*light+.10*cos(k*21.)+.18*(1.-st.y));
  c=base+(.22+1.4*length(N))*mix(tint,float3(1),.68)*spec+glint*(.16+v.x*v.x);
  c+=max(0.,1.-l.b*9.)*.39;
  c+=noise(a.pos.xy)*.016;
 }else if(m==5){
  float g=dot(l.rgb,float3(.21,.72,.07));
  float3 du=mix(p.refl.xyz,tint,pow(max(0.,g),.82));
  c=mix(l.rgb,du,p.refl.w);
 }else if(m==6){
  float tt=dot(uv-.5,p.refl.xy);
  float fade=clamp(.5+tt,0.,1.);alpha*=pow(1-fade,1.64);
 }else if(m==9){
  float2 v=st-.5;float rr=length(v);
  c=tex.sample(smp,.5+v*(1.+rr*rr*p.tail.w)).rgb*tint;
 }
 float spec=p.key.z;
 if(spec>.001){
  float refl=uv.x*.86-uv.y*.32+dot(a.n,float3(.71,.43,.4))+.5+sin(t*.833)*.61;
  float3 sun=float3(.95,.987,1);
  c+=spec*(fall(refl*4.5)*.106+fall((refl-.21)*60.)*.041+fall((refl+.19)*16.)*.06);
  float rz=max(.0,-d);float light=.95-.73*uv.y+.07*sin(uv.x*12.);
  c=mix(c,sun,clamp(spec*light*fall((rz-1.3)/1.36),0.,.93));
  c+=spec*.025*fall((rz-2.)*.08);
  c*=1-spec*.39*fall((rz-6.)*.314);
 }
 if(p.fx.x!=0) c*=1.-p.fx.x*dot(uv-.5,uv-.5);
 if(p.key.w>0)alpha*=smoothstep(0.,p.key.w,uv.y)*smoothstep(0.,p.key.w,1.-uv.y);
 if(p.tail.w>0&&m==0){
  float s=uv.x*.817+uv.y*.183;
  alpha*=1.-smoothstep(p.tail.w-.021,p.tail.w+.022,s);
 }
 if(p.tail.w<0&&m==0){
  float s=uv.x*.817+uv.y*.183;alpha*=smoothstep(-p.tail.w-.021,-p.tail.w+.022,s);
 }
 return float4(c,e*alpha*A);
}
