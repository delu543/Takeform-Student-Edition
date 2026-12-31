#!/bin/zsh -f
set -eu
umask 077
SRC=${0:A:h:h}/studio/native
D=$1
mkdir -p "$D"
clang++ -std=c++20 -O3 -fobjc-arc -framework Metal -framework Foundation -dynamiclib "$SRC/scene.mm" -o "$D/.scene.$$.dylib"
clang -O3 -fobjc-arc -framework Foundation -framework VideoToolbox -framework CoreVideo -framework CoreMedia -dynamiclib "$SRC/motion.m" -o "$D/.motion.$$.dylib"
clang++ -std=c++20 -O3 -fobjc-arc -framework Metal -framework Foundation -dynamiclib "$SRC/surface.mm" -o "$D/.surface.$$.dylib"
mv "$D/.surface.$$.dylib" "$D/surface.dylib"
mv "$D/.scene.$$.dylib" "$D/scene.dylib"
mv "$D/.motion.$$.dylib" "$D/motion.dylib"
clang -O3 -fobjc-arc -Wno-deprecated-declarations -framework AVFoundation -framework Foundation -framework CoreVideo -framework CoreMedia "$SRC/scan.m" -o "$D/.scan.$$"
mv "$D/.scan.$$" "$D/scan"
clang -O3 -fobjc-arc -framework Foundation -framework Vision -framework CoreGraphics -framework CoreVideo -dynamiclib "$SRC/safe.m" -o "$D/.safe.$$.dylib"
mv "$D/.safe.$$.dylib" "$D/safe.dylib"
