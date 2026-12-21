# Velocity-DB

Windows向けRDBMS管理ツール。SQL Server / PostgreSQL / MySQL に ODBC 経由で接続し、3ペインUIでクエリ実行・結果編集・スキーマ閲覧を行う。

## 特徴

- オブジェクトツリー、SQLエディタ、結果グリッドを3ペインで表示
- ODBC経由でSQL Server、PostgreSQL、MySQLに接続
- セルの編集内容からUPDATE文やINSERT文を自動生成
- Monaco EditorでVS Codeと同等の編集機能と入力補完を利用
- ER図でテーブルの関連を確認。A5:ERファイルのインポートにも対応

## 動作環境

- Windows 11 **HOME** (x64)
- WebView2 Runtime (Windows 10 1803 以降は標準搭載)
- 接続先 DB の ODBC ドライバ (SQL Server 18 / psqlODBC / MySQL Connector/ODBC 8.4)

## インストール

[Releases](../../releases) から `Velocity-DB-windows-x64.zip` をダウンロードし任意のフォルダに展開する。

ODBC ドライバは公式サイトから入手する。

- [ODBC Driver for SQL Server](https://learn.microsoft.com/ja-jp/sql/connect/odbc/download-odbc-driver-for-sql-server)
- [psqlODBC](https://www.postgresql.org/ftp/odbc/)
- [MySQL Connector/ODBC](https://dev.mysql.com/downloads/connector/odbc/)

## ビルド

**PowerShell 7以降**で実行する。Windows PowerShell 5.1では、以下の手順で使う`&&`を利用できない。

| 必要なツール | 条件 |
| --- | --- |
| Visual Studio 2026 Stable (18.x) | C++ビルドツールとWindows SDKを導入する。Build Toolsでも可 |
| [mise](https://mise.jdx.dev/installing-mise.html) | [mise.toml](./mise.toml)の`min_version`以上 |
| uv | [pyproject.toml](./pyproject.toml)の指定版 |

`mise`と`uv`をPATHに追加する。Dockerやグローバル版のVite+ CLIは不要。

### 初回セットアップ

**1. リポジトリのルートに移動する。** まだ取得していない場合は次を実行する。

```powershell
git clone https://github.com/TakumiOkayasu/Velocity-DB.git && cd Velocity-DB
```

**2. 依存関係をインストールしてビルドする。** 途中で失敗すると、以降のコマンドは実行されない。

```powershell
uv sync --locked &&
mise trust &&
mise install --locked node bun cmake ninja github:llvm/llvm-project &&
uv run --locked scripts/pdg.py build all
```

**3. `build/Release/VelocityDB.exe`が生成されたことを確認する。**

次回からは[開発コマンド](#開発コマンド)を使う。miseやPython仮想環境の有効化は不要。
ツールの指定版が変わったときだけ、対象のツールを`mise install --locked`で再度インストールする。

フロントエンドとバックエンドは既定で順番にビルドする。実機で短縮を確認できた場合は
`uv run --locked scripts/pdg.py build all --parallel`で並列実行できる。

### セットアップ中に警告やエラーが出たら

`$LASTEXITCODE`は最後に実行した外部コマンドの終了コードを示す。
`&&`でビルドまで進んだ場合、直前の`mise install`は成功している。

| 表示 | 対応 |
| --- | --- |
| `unsupported lockfile version` / `mise version ... is required` | `mise --version`でバージョンを確認し、miseを更新する。`--locked`を付けたまま再実行する |
| `No untrusted config files found` | 新たに信頼する設定がないため、そのまま進める |
| 個人用ツールのlock警告 | `mise install`の終了コードが`0`なら導入成功。`0`以外なら[エラーの詳細を確認する](./docs/TROUBLESHOOTING.md#miseのllvmセットアップ) |
| 既存の`.venv`で`no Python executable was found` | [Python環境を復旧する](./docs/TROUBLESHOOTING.md#python環境の復旧) |

## 開発コマンド

リポジトリのルートで、目的に合うコマンドを実行する。

```powershell
uv run --locked scripts/pdg.py dev           # 開発サーバー (localhost:5173)
uv run --locked scripts/pdg.py test frontend # Vitest (Vite+)
uv run --locked scripts/pdg.py test backend  # Google Test
uv run --locked scripts/pdg.py lint          # Vite+ (Oxlint/Oxfmt) + clang-format
uv run --locked scripts/pdg.py check Release # lint + test + build 一括
```

### LLVMだけをインストール・更新する

初回セットアップでLLVMを導入済みなら、指定版が変わるまで再実行は不要。
リポジトリのルートで次を実行する。

```powershell
mise trust && mise install --locked github:llvm/llvm-project
```

ツール名を指定すると、`mise.toml`で固定したLLVMだけをインストールできる。
省略すると個人設定のツールも対象になり、未固定のツールがあると失敗する場合がある。

`pdg.py`はmiseが管理する`clang-format`を絶対パスで実行する。LLVMをPATHに追加する必要はない。
未導入の場合や指定版と異なる場合は、整形前に停止する。lint中の自動インストールやwinget版への切り替えは行わない。

### LLVMの固定バージョンを変更する

Windows x64とLinux x64では同じLLVM公式リリースを使い、配布元のURLとチェックサムをOSごとに固定する。
他のOSやCPUは検証対象外。公式アーカイブにはLLVM一式が含まれるため、初回はダウンロードと展開に大きな空き容量が必要。

1. `mise.toml`のLLVMバージョンを変更する。
2. `mise lock --platform linux-x64,windows-x64`で両OSの`mise.lock`を更新する。
3. 両ファイルを同じPRに含め、CIで両OSのテストが通り、整形結果が一致することを確認する。

週次のTool Version Upgradeも同じ設定を使う。[開発ツールのバージョン管理](./docs/VISUAL_STUDIO_SETUP.md#開発ツールのバージョン管理)も参照。

## ローカルとCIの検証

[初回セットアップ](#初回セットアップ)の後、次のコマンドでまとめて検証する。

```powershell
uv run --locked scripts/pdg.py check Release
```

`check`はPythonのlint、ビルドスクリプトのテスト (両OSのLLVMのlock検証を含む)、製品コードのlint、
フロントエンドのテスト、ビルド、バックエンドのテスト、CSVの並列反復テストを順に実行する。

CIの一部だけを再現する場合は、該当する行を実行する。

```powershell
uv run --locked scripts/pdg.py lint python
uv run --locked scripts/pdg.py test scripts
uv run --locked scripts/pdg.py lint frontend
uv run --locked scripts/pdg.py build frontend
uv run --locked scripts/pdg.py test frontend
uv run --locked scripts/pdg.py build backend
uv run --locked scripts/pdg.py test backend
```

`test scripts`はインストール済みのLLVMを使う統合テストも実行する。
LLVMなしでPythonの単体テストだけを実行するには、`uv run --locked pytest scripts/tests`を使う。

### ローカルとCIでバージョンをそろえる仕組み

通常のPRでは、CIでもローカルでも`pdg.py`と`CMakePresets.json`を使う。

| 対象 | バージョンの指定元 |
| --- | --- |
| Python / uv | `.python-version` / `pyproject.toml` |
| Ruff、pytestなどのPython依存関係 | `uv.lock` |
| Node、Bun、LLVM、CMake、Ninja | `mise.toml`と`mise.lock` |
| Vite+とnpmパッケージ | `frontend/package.json`と`frontend/bun.lock` |

`uv run --locked`は開発用の依存関係をそろえ、設定と`uv.lock`が一致しなければ停止する。
`pdg.py`はmiseからNode、Bun、CMake、Ninjaの指定版のパスを取得し、各ツールを直接実行する。
`[tool_config] locked = true`により、通常のインストールやツールの実行では`mise.lock`を更新しない。
ツールの指定版を変更する場合は`mise.toml`を編集し、`mise lock --platform linux-x64,windows-x64`で更新する。

フロントエンドの依存関係は毎回`bun.lock`に従ってインストールする。依存関係を更新するときだけ、明示的に`bun.lock`を更新する。
パッケージスクリプト内の`vp`は`frontend/node_modules`のVite+を使う。

Visual Studio 2026 StableとWindows SDKは事前にインストールする。Visual Studioの検出には共通の`vswhere`を使う。
OS、Visual Studio、SDKのパッチバージョンは環境によって異なる。選択されたバージョンはビルドログで確認できる。

リリース用とベンチマーク用のワークフローは、通常のPRとは検証範囲が異なる。

## ドキュメント

- [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) — レイヤー構造とコンポーネント
- [docs/TROUBLESHOOTING.md](./docs/TROUBLESHOOTING.md) — トラブルシューティング
- [docs/VISUAL_STUDIO_SETUP.md](./docs/VISUAL_STUDIO_SETUP.md) — VS2026 デバッグ手順

## 謝辞

以下の OSS を利用している。

- [webview/webview](https://github.com/webview/webview)
- [simdjson](https://github.com/simdjson/simdjson)
- [pugixml](https://github.com/zeux/pugixml)
- [Monaco Editor](https://github.com/microsoft/monaco-editor)
- [TanStack Table](https://tanstack.com/table)
- [React Flow](https://reactflow.dev/)
- [Zustand](https://github.com/pmndrs/zustand)
- [Vite+](https://viteplus.dev/)
- [Oxc](https://oxc.rs/)
