#!/usr/bin/env bash
set -e

BUILD_MODE=$1
PATCHES_VER="${PATCH_TAG}"

if [ "$BUILD_MODE" == "dev" ]; then
  MODULE_ID="youtube-morphe-dev-mount-root"
  MODULE_NAME="YouTube Morphe Dev (Mount Root)"
  APK_OUT="youtube_dev_${YT_VERSION}_arm64-v8a.apk"
  ZIP_OUT="youtube_dev_root_mount_${YT_VERSION}_Magisk.zip"
  UPDATE_JSON_PATH="https://raw.githubusercontent.com/tongduychuong/yt_patch_nonroot_root/main/update/update_dev.json"
else
  MODULE_ID="youtube-morphe-mount-root"
  MODULE_NAME="YouTube Morphe (Mount Root)"
  APK_OUT="youtube_${YT_VERSION}_arm64-v8a.apk"
  ZIP_OUT="youtube_root_mount_${YT_VERSION}_Magisk.zip"
  UPDATE_JSON_PATH="https://raw.githubusercontent.com/tongduychuong/yt_patch_nonroot_root/main/update/update.json"
fi

# ==========================================
# 1. BUILD BẢN NON-ROOT (Đổi package name để cài độc lập)
# ==========================================
cat << 'EOF' > options_nonroot.json
[
  {
    "patchName": "GmsCore support",
    "options": {
      "packageName": "com.google.tdc.android.youtube"
    }
  }
]
EOF

echo "- Đang tiến hành patch và ký Keystore cho bản Non-Root độc lập..."
java -jar morphe-cli.jar patch -p patches.mpp \
  --options options_nonroot.json \
  -O "GmsCore support:packageName=com.google.tdc.android.youtube" \
  -d "Custom branding" \
  -e "" \
  --out "unaligned_non_root.apk" youtube.apk

# Chỉ giữ kiến trúc arm64-v8a cho bản Non-Root để giảm dung lượng
if unzip -l unaligned_non_root.apk | grep -q "lib/arm64-v8a/"; then
  echo "- Đang lọc chỉ giữ kiến trúc arm64-v8a cho bản Non-Root..."
  zip -d unaligned_non_root.apk "lib/armeabi-v7a/*" "lib/armeabi/*" "lib/x86/*" "lib/x86_64/*" || true
else
  echo "- CẢNH BÁO: Không tìm thấy lib/arm64-v8a/, giữ nguyên lib hiện có."
fi

zipalign -v -f 4 unaligned_non_root.apk aligned_non_root.apk
apksigner sign --ks "$KS_PATH" --ks-pass pass:"$KS_PASS" --ks-key-alias "$KS_ALIAS" --key-pass pass:"$KS_KEY_PASS" --out "$APK_OUT" aligned_non_root.apk
rm -f unaligned_non_root.apk aligned_non_root.apk

# ==========================================
# 2. BUILD BẢN ROOT MOUNT (Dùng package gốc để mount Magisk)
# ==========================================
echo "- Đang tiến hành patch bản Root Mount cho module Magisk..."
java -jar morphe-cli.jar patch -p patches.mpp --mount -d "GmsCore support" -d "Custom branding" -e "" --out "unaligned_base.apk" youtube.apk
zip -d unaligned_base.apk "lib/*" || true

zipalign -v -f 4 unaligned_base.apk aligned_base.apk
apksigner sign --ks "$KS_PATH" --ks-pass pass:"$KS_PASS" --ks-key-alias "$KS_ALIAS" --key-pass pass:"$KS_KEY_PASS" --out base.apk aligned_base.apk

# ==========================================
# TẠO MAGISK MODULE ZIP
# ==========================================
BASE_TEMPLATE=$(mktemp -d -p "/tmp")
mkdir -p "$BASE_TEMPLATE/META-INF/com/google/android" "$BASE_TEMPLATE/stock"

cp -f base.apk "$BASE_TEMPLATE/base.apk"
cp -f youtube.apk "$BASE_TEMPLATE/stock/base.apk"

# Đưa thư mục bin (đã được trích xuất sẵn ở root) vào template module
if [ -d "bin" ]; then
  cp -r bin "$BASE_TEMPLATE/"
fi

# Sử dụng BUILD_COUNTER truyền từ GitHub Actions (mặc định là 1 nếu chạy thủ công)
VERSION_CODE_NUM=${BUILD_COUNTER:-1}

cat << EOF > "$BASE_TEMPLATE/module.prop"
id=${MODULE_ID}
name=${MODULE_NAME}
version=${YT_VERSION} (patches ${PATCHES_VER})
versionCode=${VERSION_CODE_NUM}
author=TDC Builder
description=${MODULE_NAME} Module with Stock APK.
updateJson=${UPDATE_JSON_PATH}
EOF

cat << 'EOF' > "$BASE_TEMPLATE/customize.sh"
#!/system/bin/sh
ARCH=$(getprop ro.product.cpu.abi)
ui_print "- Device Architecture: $ARCH"

case "$ARCH" in
  arm64-v8a*) BIN_DIR="$MODPATH/bin/arm64" ;;
  armeabi*) BIN_DIR="$MODPATH/bin/arm" ;;
  x86_64*) BIN_DIR="$MODPATH/bin/x64" ;;
  x86*) BIN_DIR="$MODPATH/bin/x86" ;;
  *) BIN_DIR="$MODPATH/bin/arm64" ;;
esac

if [ -d "$BIN_DIR" ]; then
  ui_print "- Setting up j-hc binaries from $BIN_DIR..."
  chmod -R +x "$BIN_DIR"
  if [ -f "$BIN_DIR/ksu_profile" ]; then
    "$BIN_DIR/ksu_profile" setup com.google.android.youtube >/dev/null 2>&1 || true
  fi
fi

PKG_NAME="com.google.android.youtube"

# Cài đặt đè trực tiếp stock YouTube mới (giữ nguyên settings)
if [ -f "$MODPATH/stock/base.apk" ]; then
  ui_print "- Đang cập nhật đè stock YouTube (giữ nguyên settings)..."
  pm install -r -d "$MODPATH/stock/base.apk" >/dev/null 2>&1
  ui_print "- Hoàn tất cài đặt stock YouTube!"
else
  ui_print "! Không tìm thấy file stock base.apk trong module!"
fi

set_perm_recursive "$MODPATH" 0 0 0755 0644
chmod -R +x "$MODPATH/bin" 2>/dev/null || true
EOF

cat << 'EOF' > "$BASE_TEMPLATE/service.sh"
#!/system/bin/sh
MODDIR=${0%/*}

while [ "$(getprop sys.boot_completed)" != "1" ]; do
  sleep 3
done

PKG_NAME="com.google.android.youtube"
TARGET_APK=$(pm path $PKG_NAME | head -n 1 | cut -d':' -f2)

if [ -n "$TARGET_APK" ] && [ -f "$MODDIR/base.apk" ]; then
  mount -o bind "$MODDIR/base.apk" "$TARGET_APK"
  am force-stop $PKG_NAME >/dev/null 2>&1
fi
EOF
chmod +x "$BASE_TEMPLATE/service.sh"

cat << EOF > "$BASE_TEMPLATE/META-INF/com/google/android/update-binary"
#!/sbin/sh
UMASK=022
ZIPFILE="\$3"
MODPATH="/data/adb/modules/${MODULE_ID}"
mkdir -p "\$MODPATH"
unzip -o "\$ZIPFILE" -x "META-INF/*" -d "\$MODPATH"
set_perm_recursive "\$MODPATH" 0 0 0755 0644
EOF

echo "# MAGISK INSTALLER" > "$BASE_TEMPLATE/META-INF/com/google/android/updater-script"

cd "$BASE_TEMPLATE"
7z a -tzip -mx=9 -mm=Deflate -mfb=258 "$OLDPWD/$ZIP_OUT" ./*
cd "$OLDPWD"

rm -rf "$BASE_TEMPLATE" bin bin_temp *.jks unaligned_base.apk aligned_base.apk base.apk options_nonroot.json
