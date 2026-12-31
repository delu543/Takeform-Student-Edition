#import <Foundation/Foundation.h>
#import <VideoToolbox/VideoToolbox.h>
#import <CoreVideo/CoreVideo.h>
#import <arm_neon.h>
#import <math.h>
typedef unsigned char B;
typedef struct {
 int w,h,prev;
 void *engine;
 CVPixelBufferRef a,b,c;
} Session;

static CVPixelBufferRef buffer(int w,int h){
 CVPixelBufferRef buf=NULL;
 NSDictionary *d=@{(id)kCVPixelBufferIOSurfacePropertiesKey:@{},(id)kCVPixelBufferMetalCompatibilityKey:@YES};
 CVReturn code=CVPixelBufferCreate(NULL,w,h,kCVPixelFormatType_64RGBAHalf,(__bridge CFDictionaryRef)d,&buf);
 if(code) return NULL;
 CVBufferSetAttachment(buf,kCVImageBufferColorPrimariesKey,kCVImageBufferColorPrimaries_ITU_R_709_2,kCVAttachmentMode_ShouldPropagate);
 CVBufferSetAttachment(buf,kCVImageBufferTransferFunctionKey,kCVImageBufferTransferFunction_sRGB,kCVAttachmentMode_ShouldPropagate);
 return buf;
}
static void put(CVPixelBufferRef v,const B *in){
 CVPixelBufferLockBaseAddress(v,0);
 int h=(int)CVPixelBufferGetHeight(v),w=(int)CVPixelBufferGetWidth(v);
 size_t stride=CVPixelBufferGetBytesPerRow(v);
 for(int y=0;y<h;y++){
  __fp16 *p=(__fp16 *)((B*)CVPixelBufferGetBaseAddress(v)+y*stride);const B *src=in+y*w*3;
  int x=0;
  for(;x<=w-8;x+=8){
   uint8x8x3_t v=vld3_u8(src+x*3);float16x8x4_t a;
   for(int k=0;k<3;k++)a.val[k]=vmulq_n_f16(vcvtq_f16_u16(vmovl_u8(v.val[2-k])),1.f/255);
   a.val[3]=vdupq_n_f16(1);vst4q_f16(p+x*4,a);
  }
  for(;x<w;x++){for(int k=0;k<3;k++)p[x*4+k]=src[x*3+2-k]*(1.f/255);p[x*4+3]=1;}
 }
 CVPixelBufferUnlockBaseAddress(v,0);
}
static void get(CVPixelBufferRef v,B* __restrict out){
 CVPixelBufferLockBaseAddress(v,kCVPixelBufferLock_ReadOnly);
 int h=(int)CVPixelBufferGetHeight(v),w=(int)CVPixelBufferGetWidth(v);
 size_t stride=CVPixelBufferGetBytesPerRow(v);
 for(int y=0;y<h;y++){
  __fp16 *p=(__fp16 *)((B*)CVPixelBufferGetBaseAddress(v)+y*stride);B *dst=out+y*w*3;
  int x=0;
  for(;x<=w-8;x+=8){
   float16x8x4_t a=vld4q_f16(p+x*4);uint8x8x3_t b;
   for(int k=0;k<3;k++)b.val[2-k]=vqmovn_u16(vcvtnq_u16_f16(vmulq_n_f16(a.val[k],255)));
   vst3_u8(dst+x*3,b);
  }
  for(;x<w;x++){for(int k=0;k<3;k++)dst[x*3+k]=fmax(0,fmin(255,p[x*4+2-k]*255+.5f));}
 }
 CVPixelBufferUnlockBaseAddress(v,kCVPixelBufferLock_ReadOnly);
}
Session* createSession(int w,int h,int scale){
 @autoreleasepool{
 if(scale!=1)return NULL;
 id<VTFrameProcessorConfiguration> config=[[VTFrameRateConversionConfiguration alloc] initWithFrameWidth:w frameHeight:h usePrecomputedFlow:NO qualityPrioritization:2 revision:1];
 VTFrameProcessor *p=[VTFrameProcessor new];
 NSError *err=nil;
 if(!config||![p startSessionWithConfiguration:config error:&err]){NSLog(@"Config %@",err);return NULL;}
 Session *s=calloc(1,sizeof(Session));s->engine=(__bridge_retained void*)p;
 s->w=w;s->h=h;s->prev=-1;
 s->a=buffer(w,h);s->b=buffer(w,h);s->c=buffer(w,h);
 return s;
 }}
void retire(Session *s){@autoreleasepool{
 if(!s)return;
 VTFrameProcessor *p=(__bridge_transfer VTFrameProcessor*)s->engine;
 [p endSession];CVPixelBufferRelease(s->a);CVPixelBufferRelease(s->b);CVPixelBufferRelease(s->c);
 free(s);
}}
static VTFrameProcessorFrame *frame(CVPixelBufferRef b,int time){return [[VTFrameProcessorFrame alloc] initWithBuffer:b presentationTimeStamp:CMTimeMake(time,24000)];}
int runMotion(Session *s,B *a,B *b,B *out,float phase,int no){
 @autoreleasepool{
 if(!s)return -1;
 VTFrameProcessor *p=(__bridge VTFrameProcessor*)s->engine; NSError *err=nil;
 id<VTFrameProcessorParameters> param;
 if(no==s->prev+1 && s->prev>=0){CVPixelBufferRef temp=s->a;s->a=s->b;s->b=temp;put(s->b,b);}
   else if(no!=s->prev){put(s->a,a);put(s->b,b);}
   param=[[VTFrameRateConversionParameters alloc] initWithSourceFrame:frame(s->a,no*1000) nextFrame:frame(s->b,no*1000+1000) opticalFlow:nil interpolationPhase:@[@(phase)] submissionMode:1 destinationFrames:@[frame(s->c,no*1000+lroundf(1000*phase))]];
 if (!param||![p processWithParameters:param error:&err]){NSLog(@"processing %@",err);return -1;}
 get(s->c,out);
 s->prev=no;
 return 0;
 }}
