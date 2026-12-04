#!/bin/sh
# 生成 Android 目标编译器包装器（不需要 NDK 自带的 x86 clang）
# 用法: ./android-clang.sh <NDK根目录> <输出目录>
set -e
NDK=${1:?用法: android-clang.sh <NDK根目录> <输出目录>}
OUT=${2:-./android-toolchain}
S=$NDK/toolchains/llvm/prebuilt/linux-x86_64/sysroot
R=$(ls -d $NDK/toolchains/llvm/prebuilt/linux-x86_64/lib/clang/* | head -1)
mkdir -p "$OUT/inc"
cat > "$OUT/cc" <<CC
#!/bin/sh
exec clang --target=aarch64-linux-android30 --sysroot=$S --rtlib=compiler-rt \\
     -resource-dir=$R -fuse-ld=lld -idirafter $OUT/inc "\$@"
CC
cat > "$OUT/cxx" <<CXX
#!/bin/sh
exec clang++ --target=aarch64-linux-android30 --sysroot=$S --rtlib=compiler-rt \\
     -resource-dir=$R -fuse-ld=lld -idirafter $OUT/inc -stdlib=libc++ "\$@"
CXX
chmod +x "$OUT/cc" "$OUT/cxx"
echo "已生成: $OUT/cc  $OUT/cxx"
echo "cmake 用法:"
echo "  cmake .. -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=aarch64 \\"
echo "           -DCMAKE_C_COMPILER=$OUT/cc -DCMAKE_CXX_COMPILER=$OUT/cxx"
