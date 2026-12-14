# Visual Studio 2026 での開発・デバッグ手順

## 前提条件

1. Visual Studio 2026 (18.x) の最新Stable版がインストールされていること
2. 「C++ によるデスクトップ開発」ワークロードとEnglish言語パックがインストールされていること
3. miseがPATHにあり、[初回セットアップ](../README.md#初回セットアップ)を完了していること
   - Node/Bun/LLVM/CMake/Ninjaは`mise.toml`と`mise.lock`で管理。グローバル`vp`とDockerは不要。
4. `pyproject.toml`で指定したuvが利用できること (Pythonはuvが導入)
   - インストール: `winget install astral-sh.uv`

ビルド用の子プロセスでは`VSLANG=1033`を指定し、MSVCの診断を英語にそろえる。
英語リソースがない場合は[Visual Studio InstallerのLanguage packs](https://learn.microsoft.com/en-us/visualstudio/install/modify-visual-studio#modify-language-packs)でEnglishを追加する。
Japaneseは残してよい。IDEの表示言語は[International Settings](https://learn.microsoft.com/en-us/visualstudio/ide/reference/lcid-devenv-exe)の別設定で、英語へ切り替える必要はない。

## 開発ツールのバージョン管理

VS以外も更新対象とする。バージョンを複数の設定に重複定義せず、次の正本を更新する。
「必要な下限」「固定版」「環境依存」を区別し、全ツールがローカル/CIで完全一致しているとは扱わない。

| ツール | 指定元・現状 | 更新とローカル/CIの関係 |
| --- | --- | --- |
| Visual Studio / MSVC / Windows SDK | VS 2026 Stable (18.x)、選択したインストールのtoolset/SDK | Installerで更新。CIはrunner配布版。実行ログで版を確認 |
| CMake | `mise.toml` / `mise.lock` | Windows/Linuxの固定版をmiseで導入。`pdg.py`は`mise which`で解決した実体を使用。Presets形式の下限は3.25 |
| Ninja | `mise.toml` / `mise.lock` | Windows/Linuxの固定版をmiseで導入し、VS同梱版を使用しない |
| Python | `.python-version` | 両環境で同じパッチ版を使用 |
| uv / Ruff / pytest | uvは`pyproject.toml`、Ruff/pytestは`uv.lock` | setup-uvも同じuv指定を参照。`uvx`による都度の最新版取得は通常CIから除去 |
| Node / Bun | `mise.toml` / `mise.lock` | Windows/Linuxの配布物をlockし、ローカル・CIのpdg.pyが同じ版を選択 |
| Vite+ / Oxlint / Oxfmt / Vitest / TypeScript等 | `frontend/package.json`と`frontend/bun.lock` | 依存更新時に両方を更新し、frontend lint・型検査・テスト・buildを確認 |
| LLVM / clang-format | `mise.toml` (現在23.1.1) と`mise.lock` | Windows/Linuxの公式配布物をlockし、両OSの整形結果一致をCIで検証 |
| mise | `mise.toml`の`min_version` (2026.9.16以上) | CIはmise-action v5.0.1をSHA固定し、`minimum_release_age: 24h`で安定版を選択。本体の完全固定は行わず、ツールの固定版とは別に管理 |
| vcpkg | `vcpkg.json`の`builtin-baseline` | 同じSHAでproject-local vcpkgをcheckoutしてbootstrap |

[公式CMake仕様](https://cmake.org/cmake/help/latest/manual/cmake-presets.7.html#versions)に従い、
`CMakePresets.json`の`cmakeMinimumRequired`も3.25に揃える。これはPresetsの読み込み下限で、
VS 2026との組み合わせを含めた全依存の最低動作版を保証するものではない。

既存の週次`Tool Version Upgrade`はBun・vcpkg・LLVMを対象とする。
CMake・Ninjaはmise、Python開発依存はuvで個別に固定し、一括で暗黙更新しない。
固定版の更新は上表の管理元とlockを同じPRで変更し、backend build/testまで検証する。
通常PR CIとローカルの共通コマンドは[README](../README.md#ローカルとciの検証)を参照。

## ツールチェーンの選択と更新

統合CLIはVisual Studio Installer同梱の`vswhere.exe`で、C++ x64ツールを備えた
最新のVS 2026 Stableを選択する。VS 2022・Preview/Insiders・次のメジャー版は対象外。
Community / Professional / Enterprise / Build Toolsと、カスタムインストール先に対応する。
IDEを使わずビルドする場合はBuild Toolsでもよい。

Visual Studio InstallerでStable版の更新を適用する。個人環境のVSをスクリプトが自動更新することはない。
検出できない場合はInstallerで「C++ によるデスクトップ開発」とMSVC x64/x86ツールを確認する。
固定パスや旧VSへフォールバックせず、必要なインストールがなければビルドを停止する。

CIは`windows-latest`を使用する。[GitHub公式のイメージ一覧](https://github.com/actions/runner-images#available-images)では、
2026-09-14時点でVS 2026を含むWindows Server 2025イメージを指す。
`windows-2025-vs2026`への変更は必須ではないため、既存の`windows-latest`を維持する。
VSの選択はローカルと共通のPython検出処理で行い、対応する18.x Stableがなければ停止する。
`latest`の移行で将来この要件を満たさなくなった場合は、対応VSの方針と合わせて更新する。
VSのインストール版・MSVC toolset・Windows SDKをログに出力する。
CMakeキャッシュはrunner image版とMSVC toolset版で分離し、異なる環境の生成物を復元しない。
CIイメージの配布タイミングによるパッチ版の差はあり得るため、実行ログで使用版を確認する。

公式資料: [VS 2026更新履歴](https://learn.microsoft.com/en-us/visualstudio/releases/2026/release-history)、
[vswhereによるC++検出](https://github.com/microsoft/vswhere/wiki/Find-VC)、
[VS 2026 runner image](https://github.com/actions/runner-images/blob/main/images/windows/Windows2025-VS2026-Readme.md)。

## セットアップ手順

> **注**: 初回 `uv run scripts/pdg.py build backend` 実行時、project-local vcpkg が `<repo>/vcpkg/` に自動 clone されます (約 50MB、`.gitignore` 済)。CMake 4.x と VS 同梱 vcpkg-tool の世代非互換を回避するため必須です。

### 1. フロントエンドのビルド

アプリ実行時にフロントエンドが必要です。初回準備は[README](../README.md#初回セットアップ)に従い、
以降、フロントエンドだけを再ビルドするときは以下を実行してください:

```powershell
uv run --locked scripts/pdg.py build frontend
```

### 2. ソリューションを開く

本リポジトリはNinja/CMake Presetsを使用するため、`.sln`は生成しない。

1. Visual Studio 2026を起動
2. 「フォルダーを開く」を選択
3. このリポジトリのルートフォルダを選択
4. CMake Presetsの`debug`または`release`を選択

### 3. デバッグ構成の選択

ツールバーで構成を選択：

- **Debug** : デバッグ用（ブレークポイント使用可能）
- **Release** : リリース用（最適化有効）

プラットフォームは **x64** を選択してください。

### 4. デバッグ実行

- **F5** : デバッグ開始
- **Ctrl+F5** : デバッグなしで開始
- **F9** : ブレークポイントの設定/解除
- **F10** : ステップオーバー
- **F11** : ステップイン

## プロジェクト構成

| CMakeターゲット | 用途 |
| --- | --- |
| `VelocityDB` | メインアプリケーション |
| `VelocityDBCore` | コアライブラリ |
| `VelocityDBTests` | テスト実行ファイル |


## トラブルシューティング

### WebView2 が見つからない場合

WebView2 Runtime がインストールされていることを確認してください：
<https://developer.microsoft.com/en-us/microsoft-edge/webview2/>

### フロントエンドが表示されない場合

1. `frontend/dist` フォルダが存在することを確認
2. 存在しない場合は `uv run scripts/pdg.py build frontend` を実行
3. プロジェクトをリビルド（CMakeがdistをコピーします）

### ビルドエラーが発生する場合

1. Visual Studio のビルドツールが最新か確認
2. CMakeのキャッシュを削除して再構成する
3. `build` フォルダを削除してCMakeを再実行：

   ```text
   uv run scripts/pdg.py build backend --type Debug --clean
   ```

## デバッグのヒント

### ブレークポイントの設定場所

- `backend/main.cpp` - アプリケーション起動
- `backend/webview_app.cpp` - WebView初期化
- `backend/ipc_handler.cpp` - フロントエンドとの通信
- `backend/database/sqlserver_driver.cpp` - DB接続・クエリ実行

### 出力ウィンドウ

「表示」→「出力」で出力ウィンドウを表示。
デバッグ中のログメッセージを確認できます。

### 変数の監視

デバッグ中に「デバッグ」→「ウィンドウ」→「ウォッチ」で
変数の値を監視できます。
