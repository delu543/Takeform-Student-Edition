// Decode every frame once. Return one luma tile per frame, and the original
// NV12 planes only for the portrait probes and chapter posters requested.
#import <AVFoundation/AVFoundation.h>
#import <arm_neon.h>
#import <stdio.h>

static int emit(CVPixelBufferRef frame, BOOL full) {
    if (CVPixelBufferGetWidth(frame) != 1080 || CVPixelBufferGetHeight(frame) != 1920 ||
        CVPixelBufferGetPixelFormatType(frame) != kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange)
        return 1;
    if (CVPixelBufferLockBaseAddress(frame, kCVPixelBufferLock_ReadOnly)) return 2;
    uint8_t tile[240][135];
    const uint8_t *luma = CVPixelBufferGetBaseAddressOfPlane(frame, 0);
    size_t pitch = CVPixelBufferGetBytesPerRowOfPlane(frame, 0);
    for (int y = 0; y < 240; y++) {
        for (int x = 0; x < 135; x++) {
            const uint8_t *p = luma + y * 8 * pitch + x * 8;
            uint16x8_t acc = vmovl_u8(vld1_u8(p));
            for (int k = 1; k < 8; k++) acc = vaddw_u8(acc, vld1_u8(p + k * pitch));
            tile[y][x] = (vaddvq_u16(acc) + 32) >> 6;
        }
    }
    fwrite(tile, 1, sizeof(tile), stdout);
    if (full) for (int k = 0; k < 2; k++) {
        const uint8_t *src = CVPixelBufferGetBaseAddressOfPlane(frame, k);
        size_t stride = CVPixelBufferGetBytesPerRowOfPlane(frame, k);
        for (int y = 0; y < (1920 >> k); y++) fwrite(src + y * stride, 1, 1080, stdout);
    }
    CVPixelBufferUnlockBaseAddress(frame, kCVPixelBufferLock_ReadOnly);
    return ferror(stdout);
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 4) return 1;
        int fps = atoi(argv[2]);
        NSMutableIndexSet *wanted = [NSMutableIndexSet indexSet];
        for (NSString *key in [@(argv[3]) componentsSeparatedByString:@","])
            if (key.length) [wanted addIndex:key.integerValue];
        AVURLAsset *asset = [AVURLAsset URLAssetWithURL:[NSURL fileURLWithPath:@(argv[1])] options:nil];
        AVAssetTrack *track = [asset tracksWithMediaType:AVMediaTypeVideo].firstObject;
        if (!track || fps < 1) return 2;
        AVAssetReader *reader = [[AVAssetReader alloc] initWithAsset:asset error:NULL];
        NSDictionary *settings = @{(id)kCVPixelBufferPixelFormatTypeKey:
            @(kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange)};
        AVAssetReaderTrackOutput *out = [AVAssetReaderTrackOutput assetReaderTrackOutputWithTrack:track outputSettings:settings];
        out.alwaysCopiesSampleData = NO;
        if (![reader canAddOutput:out]) return 3;
        [reader addOutput:out];
        if (![reader startReading]) return 4;
        int i = 0;
        while (1) @autoreleasepool {
            CMSampleBufferRef s = [out copyNextSampleBuffer];
            if (!s) break;
            CVPixelBufferRef frame = CMSampleBufferGetImageBuffer(s);
            if (!frame || CMTimeCompare(CMSampleBufferGetPresentationTimeStamp(s), CMTimeMake(i, fps)) ||
                emit(frame, [wanted containsIndex:i])) return 5;
            CFRelease(s);
            i++;
        }
        return reader.status == AVAssetReaderStatusCompleted && !fflush(stdout) ? 0 : 6;
    }
}
