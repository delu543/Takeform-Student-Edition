// Takeform scene extension. Project the evaluated Blender mesh at the edit clock.
// Only illumination is sampled from the two adjacent transparent Cycles renders.
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#include <mutex>
static const char* msl=R"MSL(
#include <metal_stdlib>
using namespace metal;
struct O {float4 p [[position]]; float2 a;float2 b;float t;};
inline float3 proj(float4 p,device const float4 *M){
  float4 q=float4(dot(p,M[0]),dot(p,M[1]),dot(p,M[2]),dot(p,M[3]));
  float3 ndc=q.xyz/q.w;
  return ndc*float3(.5,-.5,.5)+.5;
}
vertex O vs(uint idx [[vertex_id]],device const float4 *v [[buffer(0)]],
 device const float4 *A [[buffer(1)]], device const float4 *B [[buffer(2)]],
 constant float &t [[buffer(3)]]){
  float4 p=v[idx];uint i=uint(p.w)*4;p.w=1;
  float3 a=proj(p,A+i), b=proj(p,B+i),q=mix(a,b,t);
  return {float4(q.x*2-1,1-2*q.y,q.z,1),a.xy,b.xy,t};
}
fragment float4 fs(O u [[stage_in]],texture2d<float> A [[texture(0)]],texture2d<float> B [[texture(1)]]){
  constexpr sampler s(coord::normalized,address::clamp_to_edge,filter::linear);
  float4 a=A.sample(s,u.a),b=B.sample(s,u.b);
  float2 w=float2(a.a*(1-u.t),b.a*u.t);
  float3 c=(a.rgb*w.x+b.rgb*w.y)/max(.0001f,w.x+w.y);
  return float4(c,smoothstep(.01f,.34f,w.x+w.y));
}
)MSL";
static id<MTLDevice> dev;
static id<MTLCommandQueue> queue;
static id<MTLRenderPipelineState> posePipeline;
static id<MTLDepthStencilState> ds;
static id<MTLTexture> ta,tb,col,outT,dep;
static id<MTLBuffer> verts,idx;
static uint64_t lastID=0;
static std::mutex gate;
static int tw,th;
static id<MTLTexture> tex(MTLPixelFormat f,bool sample,bool src){
  auto d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:f width:tw height:th mipmapped:NO];
  d.usage=src?MTLTextureUsageShaderRead:MTLTextureUsageRenderTarget;
  if(sample){d.textureType=MTLTextureType2DMultisample;d.sampleCount=4;d.storageMode=MTLStorageModePrivate;}
  else d.storageMode=MTLStorageModeShared;
  return [dev newTextureWithDescriptor:d];
}
extern "C" int pose(uint64_t meshID,const float* v,int n,const int* indices,int count,const float* a,const float* b,int groups,
     unsigned char* A,unsigned char* B,int w,int h,float t,unsigned char* result){
 std::lock_guard<std::mutex> lock(gate);
 @autoreleasepool{
  if(!posePipeline){
   dev=MTLCreateSystemDefaultDevice(); if(!dev)return -1;
   queue=[dev newCommandQueue];NSError* err=nil;
   auto lib=[dev newLibraryWithSource:[NSString stringWithUTF8String:msl] options:nil error:&err];
   if(!lib){NSLog(@"shader error %@",err);return -2;}
   auto p=[MTLRenderPipelineDescriptor new];p.rasterSampleCount=4;
   p.vertexFunction=[lib newFunctionWithName:@"vs"];p.fragmentFunction=[lib newFunctionWithName:@"fs"];
   p.colorAttachments[0].pixelFormat=MTLPixelFormatBGRA8Unorm;
   p.depthAttachmentPixelFormat=MTLPixelFormatDepth32Float;
   posePipeline=[dev newRenderPipelineStateWithDescriptor:p error:&err];
   if(!posePipeline){NSLog(@"pipeline error %@",err);return -3;}
   auto z=[MTLDepthStencilDescriptor new];z.depthCompareFunction=MTLCompareFunctionLessEqual;z.depthWriteEnabled=YES;
   ds=[dev newDepthStencilStateWithDescriptor:z];
  }
  if(w!=tw||h!=th){
   tw=w;th=h;ta=tex(MTLPixelFormatBGRA8Unorm,false,true);tb=tex(MTLPixelFormatBGRA8Unorm,false,true);
   col=tex(MTLPixelFormatBGRA8Unorm,true,false);outT=tex(MTLPixelFormatBGRA8Unorm,false,false);
   dep=tex(MTLPixelFormatDepth32Float,true,false);
  }
  if(meshID!=lastID){
   verts=[dev newBufferWithBytes:v length:n*16 options:MTLResourceStorageModeShared];
   idx=[dev newBufferWithBytes:indices length:count*4 options:MTLResourceStorageModeShared];if(!verts || !idx) return -5;
   lastID=meshID;
  }
  auto left=[dev newBufferWithBytes:a length:groups*64 options:MTLResourceStorageModeShared];
  auto right=[dev newBufferWithBytes:b length:groups*64 options:MTLResourceStorageModeShared];
  if(!left || !right || !col || !dep || !outT || !ta || !tb)return -6;
  auto reg=MTLRegionMake2D(0,0,w,h);
  [ta replaceRegion:reg mipmapLevel:0 withBytes:A bytesPerRow:w*4];
  [tb replaceRegion:reg mipmapLevel:0 withBytes:B bytesPerRow:w*4];
  auto rp=[MTLRenderPassDescriptor renderPassDescriptor];
  auto ca=rp.colorAttachments[0];ca.texture=col;ca.resolveTexture=outT;
  ca.loadAction=MTLLoadActionClear;ca.storeAction=MTLStoreActionMultisampleResolve;
  ca.clearColor=MTLClearColorMake(0,0,0,0);
  rp.depthAttachment.texture=dep;rp.depthAttachment.loadAction=MTLLoadActionClear;
  rp.depthAttachment.storeAction=MTLStoreActionDontCare;rp.depthAttachment.clearDepth=1;
  auto cb=[queue commandBuffer];auto e=[cb renderCommandEncoderWithDescriptor:rp];
  [e setRenderPipelineState:posePipeline];[e setDepthStencilState:ds];[e setCullMode:MTLCullModeNone];
  [e setVertexBuffer:verts offset:0 atIndex:0];[e setVertexBuffer:left offset:0 atIndex:1];
  [e setVertexBuffer:right offset:0 atIndex:2];[e setVertexBytes:&t length:4 atIndex:3];
  [e setFragmentTexture:ta atIndex:0];[e setFragmentTexture:tb atIndex:1];
  [e drawIndexedPrimitives:MTLPrimitiveTypeTriangle indexCount:count indexType:MTLIndexTypeUInt32 indexBuffer:idx indexBufferOffset:0];
  [e endEncoding];[cb commit];[cb waitUntilCompleted];
  if(cb.error){NSLog(@"pose error %@",cb.error);return -4;}
  [outT getBytes:result bytesPerRow:4*w fromRegion:reg mipmapLevel:0];return 0;
 }
}
