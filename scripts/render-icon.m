#import <AppKit/AppKit.h>

static NSData *pngAtSize(NSImage *image, NSInteger pixels) {
    NSBitmapImageRep *bitmap = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
        pixelsWide:pixels pixelsHigh:pixels bitsPerSample:8 samplesPerPixel:4 hasAlpha:YES
        isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:0 bitsPerPixel:0];
    [NSGraphicsContext saveGraphicsState];
    NSGraphicsContext.currentContext = [NSGraphicsContext graphicsContextWithBitmapImageRep:bitmap];
    [image drawInRect:NSMakeRect(0, 0, pixels, pixels) fromRect:NSZeroRect
        operation:NSCompositingOperationCopy fraction:1.0 respectFlipped:NO hints:nil];
    [NSGraphicsContext restoreGraphicsState];
    return [bitmap representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc != 3) {
            fprintf(stderr, "Usage: render-icon source.svg destination.iconset\n");
            return 2;
        }
        NSImage *image = [[NSImage alloc] initWithContentsOfFile:[NSString stringWithUTF8String:argv[1]]];
        if (!image.isValid) {
            fprintf(stderr, "Could not load icon SVG: %s\n", argv[1]);
            return 1;
        }
        image.cacheMode = NSImageCacheNever;
        NSString *destination = [NSString stringWithUTF8String:argv[2]];
        const NSInteger sizes[] = {16, 32, 128, 256, 512};
        for (NSUInteger i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++) {
            NSInteger size = sizes[i];
            for (NSInteger scale = 1; scale <= 2; scale++) {
                NSString *filename = [NSString stringWithFormat:@"icon_%ldx%ld%@.png",
                    (long)size, (long)size, scale == 2 ? @"@2x" : @""];
                NSData *png = pngAtSize(image, size * scale);
                if (![png writeToFile:[destination stringByAppendingPathComponent:filename] atomically:YES]) {
                    fprintf(stderr, "Could not write %s\n", filename.UTF8String);
                    return 1;
                }
            }
        }
        return 0;
    }
}
