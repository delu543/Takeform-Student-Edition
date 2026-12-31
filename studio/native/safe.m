// Geometry only. Inspect a small local proxy and return boxes in top-left coordinates.
// No recognized strings, face templates or media leave the process.
#import <Foundation/Foundation.h>
#import <Vision/Vision.h>
#import <CoreVideo/CoreVideo.h>

int regions(void *pixels, int width, int height, float *boxes, int capacity) {
    @autoreleasepool {
        CVPixelBufferRef buffer = NULL;
        if (CVPixelBufferCreateWithBytes(NULL, width, height, kCVPixelFormatType_32BGRA,
              pixels, width * 4, NULL, NULL, NULL, &buffer) != kCVReturnSuccess) return -1;

        VNDetectFaceRectanglesRequest *faces = [VNDetectFaceRectanglesRequest new];
        VNDetectTextRectanglesRequest *lines = [VNDetectTextRectanglesRequest new];
        VNImageRequestHandler *handler = [[VNImageRequestHandler alloc]
            initWithCVPixelBuffer:buffer options:@{}];
        BOOL ok = [handler performRequests:@[faces, lines] error:NULL];
        CVPixelBufferRelease(buffer);
        if (!ok) return -1;
        int n = 0;
        for (VNRequest *request in @[faces, lines]) {
            for (VNDetectedObjectObservation *item in request.results) {
                if (n == capacity) return -1;
                CGRect r = item.boundingBox;
                float *p = boxes + 5 * n++;
                p[0] = request == faces;
                p[1] = CGRectGetMinX(r);
                p[2] = 1 - CGRectGetMaxY(r);
                p[3] = CGRectGetMaxX(r);
                p[4] = 1 - CGRectGetMinY(r);
            }
        }
        return n;
    }
}
