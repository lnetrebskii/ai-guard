# AI Browser для macOS

AI Browser запускает установленный Google Chrome в отдельном постоянном профиле. Часовой пояс определяется по внешнему IP. При первом запуске приложение предложит установить Chrome, если его ещё нет.

## Установить и запустить

Для macOS 14+ на Apple Silicon. Команда скачает последний релиз, проверит архив и подпись, установит приложение в `~/Applications` и откроет его. Python и `uv` для установки не нужны.

```sh
curl -fsSL https://raw.githubusercontent.com/lnetrebskii/ai-guard/main/install.sh | /bin/sh
```

Или скачайте ZIP со страницы [релизов](https://github.com/lnetrebskii/ai-guard/releases). После установки AI Browser можно открывать из Finder или Dock. Профиль и сессии хранятся в `~/Library/Application Support/ai-guard/chrome/`. Для системных ссылок выберите AI Browser в настройках macOS как браузер по умолчанию.

## Диагностика

```sh
"$HOME/Applications/AI Browser.app/Contents/MacOS/ai-guard" doctor
```

Команда сверяет IP, часовой пояс и язык в отдельном временном профиле Chrome. Для ручного сброса ID Claude Code используйте `reset-device-id` с тем же исполняемым файлом. С флагом `--keep-machine-id` сохраняется `machineID`. Бэкапы и отчёты находятся в `~/.ai-guard/device-id-resets/`.

## Сборка и выпуск

Каждый push в `main` запускает тесты и [сборку macOS](https://github.com/lnetrebskii/ai-guard/actions/workflows/build-macos.yml). Архив CI доступен в результатах запуска. Пользовательские релизы публикуются отдельно из локальной сборки.

Для нового релиза обновите `VERSION` в `main` и запустите `./build-macos.sh` на macOS с `uv` и инструментами Xcode. Версия берётся из `VERSION`, а архив появляется в `dist/<архитектура>/`. Для подписи из Keychain задайте `AI_GUARD_SIGNING_IDENTITY`. Для нотарификации можно также задать `AI_GUARD_NOTARY_PROFILE`.

Создайте GitHub Release с тегом `v<версия>` на коммите `main`. Приложите локально подписанный `AI-Browser-macOS-arm64.zip` и его контрольную сумму.

```sh
shasum -a 256 AI-Browser-macOS-arm64.zip > AI-Browser-macOS-arm64.zip.sha256
gh release create "v$(cat VERSION)" --target main --latest --generate-notes \
  AI-Browser-macOS-arm64.zip AI-Browser-macOS-arm64.zip.sha256
```
