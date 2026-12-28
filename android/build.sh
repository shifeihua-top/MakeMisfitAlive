#!/usr/bin/env bash
# Compile the standalone extension, without the proprietary host or signing keys.
set -eu
cd "$(dirname "$0")"
sdk="${ANDROID_HOME:?Set ANDROID_HOME to the Android SDK directory}"
tools="$sdk/build-tools/${BUILD_TOOLS:-35.0.0}"
platform="$sdk/platforms/android-${ANDROID_API:-36}/android.jar"
mkdir -p build
work=$(mktemp -d build/tmp.XXXXXXXX)
trap 'rm -rf "$work"' EXIT
mkdir "$work/classes" "$work/dex"
javac --release 8 -encoding UTF-8 -classpath "$platform" -d "$work/classes" src/OfflineHooks.java src/com/misfitwearables/prometheus/activation/*.java
jar cf "$work/extension.jar" -C "$work/classes" .
"$tools/d8" --min-api 19 --lib "$platform" --output "$work/dex" "$work/extension.jar"
"$tools/aapt2" compile --dir res -o "$work/resources.zip"
cp "$work/dex/classes.dex" "$work/resources.zip" build/
