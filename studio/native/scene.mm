#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#include <vector>
#include <map>
using namespace std;
id<MTLDevice> dev;
id<MTLCommandQueue> q;
id<MTLRenderPipelineState> ps;
id<MTLTexture> tgt;
struct Tex {id<MTLTexture> tex;NSUInteger age;};
map<long,Tex> cache;
unsigned long tick=1;
static const int W=1080,H=1920;
extern "C" int openStage(const char *file){
 @autoreleasepool{
 dev=MTLCreateSystemDefaultDevice();q=[dev newCommandQueue];
 NSError *e=nil;
 NSString* src=[NSString stringWithContentsOfFile:[NSString stringWithUTF8String:file] encoding:NSUTF8StringEncoding error:&e];
 id<MTLLibrary> l=[dev newLibraryWithSource:src options:nil error:&e];if(!l){NSLog(@"%@",e);return -1;}
 MTLRenderPipelineDescriptor *v=[[MTLRenderPipelineDescriptor alloc] init];v.vertexFunction=[l newFunctionWithName:@"pose"];v.fragmentFunction=[l newFunctionWithName:@"paint"];
 auto a=v.colorAttachments[0];a.pixelFormat=MTLPixelFormatBGRA8Unorm;a.blendingEnabled=YES;a.sourceRGBBlendFactor=MTLBlendFactorSourceAlpha;a.destinationRGBBlendFactor=MTLBlendFactorOneMinusSourceAlpha;
 ps=[dev newRenderPipelineStateWithDescriptor:v error:&e];if(!ps){NSLog(@"%@",e);return -2;}
 auto d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:a.pixelFormat width:W height:H mipmapped:NO];
 d.storageMode=MTLStorageModeShared;d.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead;
 tgt=[dev newTextureWithDescriptor:d]; return 0;
 }}
struct Obj{long idn;int w,h;void* pixels;float f[40];};
extern "C" int run(int n,Obj *objs,void *dest){
 @autoreleasepool{
 auto cb=[q commandBuffer];
 id<MTLBlitCommandEncoder> blit=nil;vector<id<MTLTexture>> placed(n);
 for(int i=0;i<n;i++){
  Obj &p=objs[i];
  bool dynamic=p.idn<0;
  auto &entry=cache[p.idn];entry.age=tick;
  bool create=!entry.tex||entry.tex.width!=p.w||entry.tex.height!=p.h;
  if(create){
   auto d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm width:p.w height:p.h mipmapped:!dynamic&&p.w>16&&p.h>16];
   d.storageMode=MTLStorageModeShared;d.usage=MTLTextureUsageShaderRead;
   entry.tex=[dev newTextureWithDescriptor:d];
  }
  if(create||dynamic){
   [entry.tex replaceRegion:MTLRegionMake2D(0,0,p.w,p.h) mipmapLevel:0 withBytes:p.pixels bytesPerRow:p.w*4];
   if(entry.tex.mipmapLevelCount>1){
    if(!blit)blit=[cb blitCommandEncoder]; [blit generateMipmapsForTexture:entry.tex];
   }
  }
  placed[i]=entry.tex;
 }
 if(blit)[blit endEncoding];
 auto pass=[MTLRenderPassDescriptor renderPassDescriptor];
 pass.colorAttachments[0].texture=tgt;pass.colorAttachments[0].loadAction=MTLLoadActionClear;pass.colorAttachments[0].storeAction=MTLStoreActionStore;
 pass.colorAttachments[0].clearColor=MTLClearColorMake(.027,.032,.041,1);
 auto enc=[cb renderCommandEncoderWithDescriptor:pass];[enc setRenderPipelineState:ps];
 for(int j=0;j<n;j++){
  auto &p=objs[j];
  [enc setVertexBytes:&p.f length:sizeof(p.f) atIndex:0];[enc setFragmentBytes:&p.f length:sizeof(p.f) atIndex:0];
  [enc setFragmentTexture:placed[j] atIndex:0];
  [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:(fabs(p.f[6])+fabs(p.f[7])>0?6*48*6:6)];
 }
 [enc endEncoding];[cb commit];[cb waitUntilCompleted];if(cb.status==MTLCommandBufferStatusError){NSLog(@"%@",cb.error);return 1;}
 [tgt getBytes:dest bytesPerRow:W*4 fromRegion:MTLRegionMake2D(0,0,W,H) mipmapLevel:0];
 for(auto it=cache.begin();it!=cache.end();){if(it->second.age+38<tick)it=cache.erase(it);else ++it;}tick++;return 0;
 }}
