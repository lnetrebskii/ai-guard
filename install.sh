#!/bin/sh
set -eu

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

[ "$(uname -s)" = Darwin ] || fail 'AI Browser поддерживает macOS.'
arch=$(uname -m)
case "$arch" in
    arm64|x86_64) ;;
    *) fail "Нет сборки для архитектуры $arch." ;;
esac

repo=lnetrebskii/ai-guard
bundle_id=com.lnetrebskii.aiguard.browser
install_dir=${AI_GUARD_INSTALL_DIR:-"$HOME/Applications"}
destination="$install_dir/AI Browser.app"
mkdir -p "$install_dir"
lock="$install_dir/.ai-browser-install.lock"
mkdir "$lock" 2>/dev/null || fail 'Установка AI Browser уже запущена.'
stage=''
previous=''
cleanup() {
    if [ -n "$previous" ] && [ -e "$previous" ] && [ ! -e "$destination" ]; then
        mv "$previous" "$destination" || {
            printf 'Предыдущее приложение осталось в %s\n' "$previous" >&2
            rmdir "$lock"
            return
        }
    fi
    if [ -n "$stage" ]; then rm -rf "$stage"; fi
    rmdir "$lock"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
stage=$(mktemp -d "$install_dir/.ai-browser-install.XXXXXX")

curl -fsSL --retry 2 "https://api.github.com/repos/$repo/releases/latest" -o "$stage/release.json"
tag=$(/usr/bin/plutil -extract tag_name raw -o - "$stage/release.json")
printf '%s\n' "$tag" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$' || fail 'GitHub вернул неизвестный формат версии.'
asset="AI-Browser-macOS-$arch.zip"
download="https://github.com/$repo/releases/download/$tag"
curl -fsSL --retry 2 "$download/$asset" -o "$stage/$asset" || fail "В релизе $tag нет доступного архива для $arch."
curl -fsSL --retry 2 "$download/$asset.sha256" -o "$stage/checksum"
actual=$(/usr/bin/shasum -a 256 "$stage/$asset" | awk '{print $1}')
expected=$(awk 'NR == 1 {print $1}' "$stage/checksum")
[ "$actual" = "$expected" ] || fail 'Контрольная сумма архива не совпала.'

/usr/bin/ditto -x -k "$stage/$asset" "$stage"
app="$stage/AI Browser.app"
/usr/bin/codesign --verify --deep --strict \
    -R='anchor apple generic and identifier "com.lnetrebskii.aiguard.browser" and certificate leaf[subject.OU] = "5CGNWCS6JW"' "$app"
version=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$app/Contents/Info.plist")
[ "v$version" = "$tag" ] || fail 'Версия приложения не совпала с тегом GitHub.'

if [ -e "$destination" ] || [ -L "$destination" ]; then
    [ ! -L "$destination" ] && [ -d "$destination" ] || fail "Объект уже существует: $destination"
    installed_id=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$destination/Contents/Info.plist" 2>/dev/null || true)
    case "$installed_id" in
        "$bundle_id") previous="$stage/previous.app" ;;
        local.leonid.aibrowser)
            previous="$install_dir/AI Browser (legacy).app"
            [ ! -e "$previous" ] && [ ! -L "$previous" ] || fail "Старый AI Browser уже сохранён в $previous."
            ;;
        *) fail "На месте установки уже есть другое приложение: $destination" ;;
    esac
    mv "$destination" "$previous"
fi
mv "$app" "$destination"
printf 'AI Browser %s установлен в %s\n' "$tag" "$destination"
[ "$previous" != "$install_dir/AI Browser (legacy).app" ] || printf 'Старый AI Browser сохранён в %s\n' "$previous"
open -a "$destination"
