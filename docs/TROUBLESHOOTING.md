# トラブルシューティング

## WebView の部分的な描画欠け

テーブルの一部だけが欠ける場合、ログにエラーがなくても描画成功とは限らない。
「設定 → WebView」の起動設定は保存後の完全終了・再起動が必要。
[設定の意味と DOM/ネイティブ描画の切り分け手順](WEBVIEW_HOST.md) を参照。

### 欠けた状態の表示診断を残す

結果グリッドのツールバーにある「表示診断」を押すと、その時点の DOM と仮想表示範囲を
`[GridRenderDiagnostic]` の印が付いた JSON として既存のフロントエンドログへ記録する。
セルの値・列名・テーブル名・SQL・接続情報は診断の記録対象に含めない。

1. 欠けが発生したら、**再取得・リサイズ・スクロール・タブ切替をする前に**「表示診断」を押す。
   診断のために更新や再描画、スクロール移動、列幅の再計測を要求しない。
2. 欠けている範囲とタイトルのビルド識別情報が分かるスクリーンショットを、別途保存する。
   診断ボタン自体は画像を取得しない。画像にはセル値や接続先などが写り得るため、共有前に確認する。
3. 数秒待ってログの書き出しを待ち、アプリを再起動する前に `log/frontend.log` を保存する。
   再起動すると通常ログが削除される。ブラウザーだけで動かしている場合はファイルではなく、
   既存のブラウザーローカルログキャッシュへ可能な範囲で記録する。ストレージ制限等で保存できない場合がある。
4. 発生した操作手順・おおよその時刻と、必要な画像・ログを手動で共有する。自動アップロードは行わない。
   診断行以外の通常ログには別の情報が含まれ得るため、ログ全体も共有前に確認する。

記録するのは行・列の件数と数値インデックス、スクロール位置、DOM の位置・寸法、
表示に関係する限定した CSS 情報、仮想行の範囲、フロントエンドのビルド識別情報など。
大量の結果でもログを増やし過ぎないよう、DOM の行サンプルは最大 40 行、各行のセルは最大 3 個、
仮想行は最大 80 個、診断 JSON は最大 64 KiB に制限する。サンプル外の行をすべて検査した記録ではない。

DOM の行が存在するか、配置や仮想表示範囲に不整合があるかを切り分けるための情報であり、
画面に実際に描かれたピクセルを検査するものではない。
DOM の診断が正常でも表示成功の証明にはならず、WebView2 や GPU の描画障害を確定するものでもない。

## 実行中のビルドを確認する

タイトルの `v1.4.3 [build 42 / e9da292ffc29]` と `log/backend.log` の `[Build] Backend` で、
製品バージョンとは別に EXE のビルド試行番号・ソースコミットを確認できる。
`-dirty` はビルド時に Git 管理対象の変更があったことを示す（未追跡ファイルは対象外）。
Git がないソースアーカイブ等では `unknown` と表示する。番号やコミットはソースの完全性の保証ではない。

- 番号はチェックアウトごとに `.build-metadata/backend-counter` へ保存する（Git 管理外）。
  `build/` の削除、CLI の `--clean`、CMake の `clean` ではリセットしない。
  別 clone / CI の新しい checkout は 1 から始まり、この状態ファイルを削除した場合もリセットされる。
- CLI / `cmake --build` で `VelocityDBCore` に依存するターゲットをビルドすると、
  メタデータ生成に到達するたびに 1 増える。変更なしのビルドでも、識別情報の小さなソースだけを再コンパイルして再リンクする。
  configure、clean、CTest 実行だけでは増えない。ツール検出・configure 等で生成前に失敗した場合も増えない。
- 生成後にコンパイルやリンクが失敗すると番号は欠番になる。起動中/既存の EXE の番号は、
  新しい EXE のリンク成功までは変わらない。並列ジョブ内では一度だけ生成する。
  別ビルドディレクトリ間の採番はロックで排他する。同じビルドディレクトリへの複数ビルドの同時実行はサポートしない。

`[UI ソース / 指紋]` は EXE とは別に、実際に選択されたフロントエンドディレクトリ内の
`build-info.json` を表示する。`log/backend.log` にはそのパスと完全な SHA-256 指紋、
`log/frontend.log` には起動した JavaScript に埋め込まれたソース情報を記録する。
指紋は生成された実行用アセットのファイル名・内容から計算し、同じ成果物なら同じ値になる。
フロントエンドだけのビルドでは EXE の番号は増えない。
メタデータのない旧 dist は `UI unknown`、開発サーバーへのフォールバックは `UI dev server` とする。
ビルド後の手作業によるアセット変更は再計算しないので、dist は `build-info.json` ごとコピーする。

描画不具合の報告には、タイトルが見える画像と `log/backend.log` / `log/frontend.log` を添付する。
この識別情報は切り分けのためのもので、描画欠けそのものを修正するものではない。

## ビルドエラー

### Python環境の復旧

`Project virtual environment directory ... cannot be used ... (no Python executable was found)`は、
uvが既存の`.venv`に有効なPython実行ファイルを見つけられず停止したことを示す。
`pdg.py`が起動する前のエラーなので、build/test/lintの引数を変えても復旧しない。
miseの個人用ツールに関する警告とは別問題。

ログだけでは、作成の中断・移動・別OSとの共有・実行ファイルの削除など、原因までは特定できない。
Windows/WSL間で`.venv`を共有・コピーせず、それぞれのOSで作成する。

リポジトリルートで、仮想環境を利用中のプロセスを終了し、activation中なら`deactivate`する。
既存環境を削除せず一意の名前へ退避してから、lockに従って再作成する:

```powershell
$venvBackup = '.venv.backup-' + [guid]::NewGuid().ToString('N')
Rename-Item -LiteralPath .\.venv -NewName $venvBackup -ErrorAction Stop
uv sync --locked
if ($LASTEXITCODE -ne 0) { throw 'Python環境の再作成に失敗しました。表示されたuvのエラーを確認してください。' }
uv run --locked python --version
```

退避先には元の内容が残る。新しい環境で作業できることを確認してから、不要なら退避先だけを削除する。
`.venv`が存在しない初回セットアップでは退避は不要で、`uv sync --locked`だけでよい。
`--locked`を外したり、`uv.lock`を削除したりする必要はない。
再作成が失敗した場合は、Pythonの取得失敗・権限・セキュリティソフトの検疫履歴を、実際のエラーに沿って確認する。

参考: [uvの環境同期](https://docs.astral.sh/uv/concepts/projects/sync/)、
[uvのPython管理](https://docs.astral.sh/uv/guides/install-python/)。

### フロントエンドのNode/Bunが見つからない

グローバル`vp`のインストールは不要。統合CLIは`mise.toml`に固定したNode/Bunを使い、
`bun install --frozen-lockfile`後にpackage scripts内のローカル`vp`を実行する。
古い`Vite+ (vp) not found`エラーが出る場合は、まず作業ブランチにこの移行が反映されているか確認する。

```powershell
mise trust
mise install --locked node bun
uv run --locked scripts/pdg.py lint frontend
```

`mise`自体がPythonから見つかるかは次で確認する:

```powershell
uv run --locked python -c "import shutil; print(shutil.which('mise'))"
```

`None`ならmiseをPATHへ追加し、ターミナル (内蔵ターミナルならIDE本体も) を開き直す。
Node/Bunの未導入・版不一致はfrontend操作前にエラーにする。
手動導入のNode/Bunやグローバル`vp`へのフォールバック、自動的なツール導入は行わない。
`bun.lock`不整合でfrozen installに失敗する場合は、意図した依存更新か確認してlockを更新する。

### 開発ツールの更新

Node/Bunは`mise.toml`を変更し、CIと同じmise版でWindows/Linuxのlockを更新する:

```powershell
mise lock node bun --platform linux-x64,windows-x64
mise install --locked node bun
uv run --locked scripts/pdg.py lint frontend
uv run --locked scripts/pdg.py test frontend
uv run --locked scripts/pdg.py build frontend
```

Vite+やReact等の依存関係は`frontend/package.json`と`frontend/bun.lock`を更新する。
これらのlockは管理対象が異なるため、両方をコミットする。mise本体の版を上げる場合は、
CIのmise-action指定も更新し、lock形式と両OSの互換性を確認する。

#### Vite+ の連動依存を更新する順序

`vite-plus`、`vite` alias、`vitest`、`@vitest/coverage-v8` は連動しているため、
この4依存はDependabotの通常のversion update（major/minor/patch）だけから除外する
（#821、#827、#828）。`ignore.update-types`を明示し、security updateは除外しない。
以下は通常更新の手順とし、security updateのPRでも連動依存の整合性検査を維持する。

`dependency-name: vite`はmanifestのalias名への指定で、実体の
`@voidzero-dev/vite-plus-core`には一致しない。確認したBun parserは`npm:` alias宣言を
更新対象から外し、lockfileの実体名を別の依存として読む。実体名への包括的な除外は追加しない。
根拠は[公式ignore仕様](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference#ignore--)、
[security update時の除外処理](https://github.com/dependabot/dependabot-core/blob/cbabeb7b1671021a093ac3990c9e0ac17dc20fdd/common/lib/dependabot/config/ignore_condition.rb#L40-L46)、
[Bun aliasの既存テスト](https://github.com/dependabot/dependabot-core/blob/cbabeb7b1671021a093ac3990c9e0ac17dc20fdd/bun/spec/dependabot/bun/file_parser_spec.rb#L398-L409)を参照する。

手動で更新する場合は、次の順序で進める。

1. **更新より先に互換性検証Issueを作る。** 対象バージョンの
   [公式リリース](https://github.com/voidzero-dev/vite-plus/releases)と公開済みの
   `vite-plus` の `package.json` を確認し、要求されるVite alias・Vitest・coverageの版と
   一次ソースをIssueに記録する。CLIとcoreの番号が常に同じとは推測しない。
2. 最新mainの固定Node/Bunで、`devDependencies`、対応する`overrides`、
   `frontend/bun.lock`を同じ変更に揃える。例えばVite+ 1.6.0は
   `vite = npm:@voidzero-dev/vite-plus-core@1.6.0`、`vitest = 5.1.0`を要求する。
   coverageも`5.1.0`に揃える。
3. frozen installと既存の依存整合性検査を維持し、以下を実行する。
   formatter更新で差分が必要な場合は結果を確認して修正する。

   ```powershell
   uv run --locked python -m pytest scripts/tests/test_frontend_deps.py -q
   uv run --locked scripts/pdg.py lint frontend
   uv run --locked scripts/pdg.py test frontend
   uv run --locked scripts/pdg.py build frontend
   ```

4. 検証Issueとローカル結果を参照する**draft PR**を作成し、そのhead SHAに対する
   Windows/Linuxのlint・build・testとCI対象のbrowser smokeが成功したことを記録する。
   通常の依存更新とは分け、Dependabotブランチの修正による自動マージを避ける。

#### 通常更新の自動追従と定期監査

既存の `Tool Version Upgrade` (月曜01:00 JST) は、Vite+の最新安定版と
その直前の安定版のうち、連動する4依存が公開後7日以上経過した最も新しい版を候補とする。
現行版より古い版、開発版、浮動指定は選ばない。更新候補を用意できない場合は変更しない。

互換性検証Issueを先に用意し、固定Bunでスクリプトを実行せずlockfileを生成する。
既知の脆弱性が増える場合や連動依存に既知の脆弱性が残る場合、監査が失敗する場合は
PRを作らない。既存の短命GitHub AppトークンはPR作成時に限って使用し、
既存CIでlint・build・test・browser smokeを検証する。自動マージは行わない。
同じ更新のPRがある場合や互換性検証Issueが閉じられている場合は再提案しない。
手動実行は `Tool Version Upgrade` の `vite-plus` を選択する。

既存の `Security Scan` (毎日00:00 JST) はルートとfrontendの両方の
`bun.lock` を固定Bunで監査する。インストールは行わず、終了コード0は検出なし、
1は既知の脆弱性あり、2は監査失敗を示す (いずれも0以外は失敗扱い)。
緊急のセキュリティ修正は7日間の待機を設けず手動でPRを作成し、既存CIで検証する。

### miseのLLVMセットアップ

`mise trust`で`No untrusted config files found`と表示される場合、未信頼の設定がないという意味で、
それ自体はインストール失敗ではない。まず`mise.toml`と`mise.lock`があるリポジトリルートに移動する。

`mise install --locked`を引数なしで実行すると、個人のグローバル設定のツールも対象になる。
Node/Bun/LLVM/CMake/Ninjaだけを指定して実行する:

```powershell
mise trust
mise install --locked node bun cmake ninja github:llvm/llvm-project
$LASTEXITCODE
```

成功は`0`。必ずinstallの直後に確認する。対象を限定していても、
`C:\Users\...\.config\mise\config.toml`の`uv@latest is not in the lockfile`など、
個人用ツールについて警告が出る場合がある (#746)。そのWARNだけでは対象ツールの導入失敗とは判断できない。

| 表示 | 判断・次の操作 |
| --- | --- |
| `No untrusted config files found` | 新たに信頼する設定がないという意味。導入失敗ではない |
| `unsupported lockfile version` または `mise version ... is required` | `mise --version`を確認し、`mise.toml`の`min_version`以上に更新してから同じコマンドを再実行する |
| 個人用ツールのlock警告 + install終了コード0 | 指定した導入処理は成功。`pdg.py`による固定版確認へ進む |
| install終了コードが0以外 | 後続を止め、対象ツールのERROR・ダウンロード・checksum等の詳細を確認 |
| `no Python executable was found` | miseとは別のPython環境の問題。上の復旧手順へ |

バージョンを省略したツール指定は、リポジトリの`mise.toml`の固定バージョンを使用する。
`--locked`は維持する。個人用ツールをリポジトリのlockへ追加したり、グローバル設定を削除したりしない。
リポジトリのNode/Bun/LLVM/CMake/Ninja自体のlockエラーなら、`mise.toml`と`mise.lock`を同じコミットに揃える。
Python環境が正常になった後、`uv run --locked scripts/pdg.py lint`で
mise管理のNode/Bun/clang-formatのパス・版確認とlintを実行できる。

警告の発生条件まで切り分ける場合は、
`mise --version`とinstall直後の`$LASTEXITCODE`を記録する。個人設定全体や秘密情報の提示は不要。

参考: [mise installのツール指定](https://mise.jdx.dev/cli/install.html)。

### Ninja Permission Error

```text
ninja: error: failed recompaction: Permission denied
```

- 現行CLIは自動リトライしない。失敗した操作と出力を確認してから再実行する
- VSCode/Visual Studio を閉じる
- VelocityDB.exe を終了

### Norton による CMake コンパイラ検出の誤検知

```text
CMake Error: Generator: execution of make failed.
```

Norton が `CMakeCCompilerId.exe` を `Win64:MalwareX-gen [Trj]` として誤検知・検疫し、CMake configure のコンパイラ検出が失敗する。

**対処法**: Norton の除外設定にビルドディレクトリを追加:

1. Norton Security → 設定 → ウイルス対策 → スキャン除外
2. `build/` ディレクトリのフルパスを追加
3. `vcpkg/` ディレクトリも追加 (project-local vcpkg.exe / port build 用)
4. CMake configure を再実行

### CMake configureでrules.ninjaが見つからない (#862)

```text
ninja: error: build.ninja:35: loading 'CMakeFiles\rules.ninja': The system cannot find the file specified.
```

[Issue #862](https://github.com/TakumiOkayasu/Velocity-DB/issues/862)ではbuild全体を再生成した後も、
最上位projectのC++ ABI検出中にこのエラーが出た。2026年12月14日の実機ログでは、
日本語の`/showIncludes`の定型文がUTF-8へ変換されず、CP932のバイト列としてCMake内部に残っていた。
この値をNinjaのrulesへ書く際にUTF-8からの変換が失敗し、完成した`rules.ninja`が残らない経路がある。

ログには次の値が記録されている。YAML自体はUTF-8だが、CMakeの`\xXX`は元の1バイトを表す。
先頭の`83 81 83 82`はCP932の「メモ」であり、有効なUTF-8ではない。

```text
Found prefix "\x83\x81\x83\x82: \x83C\x83\x93\x83N\x83\x8b\x81[\x83h \x83t\x83@\x83C\x83\x8b:  "
```

[Windowsでの最小再現](https://github.com/TakumiOkayasu/Velocity-DB/actions/runs/49222490488/job/151427096747)では、
CMake 4.4.3 / Ninja 1.13.2にCP932の文字列を渡し、入力CP=65001 / 出力CP=932の条件でrules不在を確認した。
実際のNinjaも同じ不在エラーで失敗し、CPを932/932にそろえた場合とASCII文字列の場合は成功した。
この実験はMSVCやvcpkgを使用していない。実機の入力・出力CPの具体値は未採取である。

実機のMSVCは19.52.37032.0、[#863の成功CI](https://github.com/TakumiOkayasu/Velocity-DB/actions/runs/49211722414/job/151393335569)は
19.52.37029.0だった。両方のディレクトリ名が14.52.37025でも、同一のコンパイラではない。

#866では`VSLANG=1033`で英語出力を要求したが、英語パックを追加していない実機では
同じCP932の定型文とrules不在が続いた。英語化はこの問題の必須条件ではないため、
言語の強制とEnglish言語パックの要件を撤去した。

`pdg.py build backend` / `build all`はCMakeのconfigureとbuildを実行する間だけ、
現在のコンソールの入力・出力CPをUTF-8 (65001)へそろえる。利用者の`VSLANG`は保持する。
処理終了時と例外時に元の2値へ戻す。コンソールはプロセス間で共有されるため、
実行中の変更は同じコンソールの他のプロセスにも及ぶ。強制終了時の復元は保証しない。
出力言語は既存のMSVC fingerprintに記録し、言語が変わったbuildと旧形式のbuildを一度再生成する。

入力CPだけを出力CPへ合わせると、Ninjaが渡すCP932の日本語診断をUTF-8で取得できない。
configureとbuildの両方を同じUTF-8環境で実行し、ファイル生成とログ取得の条件をそろえる。
直接CMakeやNinjaを実行する場合は、この`pdg`の補正が適用されないため、同じ入出力CPが必要になる。

実機で使用された[vcpkg-toolの実装](https://github.com/microsoft/vcpkg-tool/blob/43a535d19973ad34883828ded8ccac274e6905ed/src/vcpkg.cpp)も、
起動中は両CPをUTF-8に変更し、終了時に元へ戻す。依存ライブラリのビルド成功だけでは、
その後の親CMakeが同じ文字コードの条件で実行されたとは判断できない。

CMake 4.4.3のNinja generatorはrulesとbuildのファイルを閉じてから`recompact`を実行する。
ABI検出用の`TryCompile-*`は一意に生成され、古いScratchはCMake自身が起動時に削除する。
`CMAKE_CXX_COMPILER_WORKS=TRUE`はABI検出を止めず、リンク不能をconfigure成功として扱う場合がある。
`CMAKE_C_COMPILER_FORCED=TRUE`もCompilerIdの生成は止めず、後段のABI検出などを省略する。
これらの上書きと手書きのcompile featuresは撤廃し、検出結果をCMakeに任せる。

通常の`pdg.py build backend`でもCMakeの標準出力・標準エラーを表示する。
再発時はコンパイラ識別から最初のエラーまでの出力と`build/CMakeFiles/CMakeConfigureLog.yaml`を保存する。
次のconfigureはScratchを削除するため、残っている失敗時の`TryCompile-*`も再実行前に保存する。
`build/`や`vcpkg/`の削除を繰り返すと証拠と依存ビルドの成果物が失われる。

旧設定でconfigureに成功したbuildには、ABI情報が欠けた`CMakeCCompiler.cmake`が残る場合がある。
設定の上書きを除いて同じbuildを再configureするだけでは、その検出済み情報を引き継ぐ。
再検出を確認するときは証拠を保存してから、新規buildまたはCMakeの`--fresh`を使う。
Linuxでは旧設定からの通常再configureでC ABI情報が空のまま残り、`--fresh`で再検出されることを確認した。

#### 依存ライブラリを除いた最小プロジェクト

VS 2026 Developer PowerShellで、リポジトリのルートから実行する。
毎回別の一時ディレクトリを使い、`--debug-trycompile`でABI検出の生成物を残す。

```powershell
$probe = Join-Path $env:TEMP ("velocitydb-cmake-862-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $probe | Out-Null
@'
cmake_minimum_required(VERSION 3.20)
project(CompilerProbe LANGUAGES CXX)
'@ | Set-Content -LiteralPath (Join-Path $probe "CMakeLists.txt") -Encoding ascii

uv run --locked python -c "import ctypes; k=ctypes.windll.kernel32; print('InputCP=', k.GetConsoleCP(), 'OutputCP=', k.GetConsoleOutputCP())"
mise exec cmake ninja -- ninja -t wincodepage
mise exec cmake ninja -- cmake -S $probe -B "$probe/build" -G Ninja `
    -DCMAKE_CXX_COMPILER=cl.exe -DCMAKE_CXX_STANDARD=23 `
    -DCMAKE_TOOLCHAIN_FILE:FILEPATH= --debug-trycompile 2>&1 |
    Tee-Object -FilePath "$probe/configure.log"
Write-Host "CMake exit code: $LASTEXITCODE; evidence: $probe"
```

この最小プロジェクトも失敗する場合は、アプリケーションやvcpkgに依存しない条件で切り分けられる。
成功する場合は、同じ環境で本番のproject初期化を使う回帰テストと比較する。

```powershell
$env:VELOCITYDB_TEST_CMAKE = "1"
mise exec cmake ninja -- uv run --locked python -m pytest scripts/tests/test_cmake_detection.py -q
```

再発時は上記のCPと`CMakeConfigureLog.yaml`の`Found prefix`を確認する。
生成済みの`CMakeCXXCompiler.cmake`や失敗したTryCompileも残っていれば保存する。
コンパイラ検出に失敗すると`CMakeCXXCompiler.cmake`はCMake自身に削除される場合があるため、
このファイルがないことだけでは原因を判断できない。

LinuxのCMake 4.4.3 / 公式Ninja 1.13.2 / GCC 14.2.0では、最小projectのconfigureとbuild、
古いScratchの自動削除、リンク設定を直した後の再configureが成功した。
検出を上書きした場合のABI情報欠落とリンク不能の見逃しは再現したが、元のrules不在は再現していない。
このLinuxでの結果はWindows/MSVCでの解消を保証しない。
Windowsの回帰テストでは、文字コードの補正後に実MSVCでconfigureでき、ヘッダー変更後にNinjaが再ビルドすることも確認する。
Issue #862の利用者の実機での修正後の確認は未実施である。

参考: [try_compile](https://cmake.org/cmake/help/v4.4/command/try_compile.html)、
[Ninja生成順序](https://github.com/Kitware/CMake/blob/v4.4.3/Source/cmGlobalNinjaGenerator.cxx)、
[C++コンパイラ検出](https://github.com/Kitware/CMake/blob/v4.4.3/Modules/CMakeTestCXXCompiler.cmake)、
[Cコンパイラ検出](https://github.com/Kitware/CMake/blob/v4.4.3/Modules/CMakeTestCCompiler.cmake)、
[プロセス出力のデコード](https://github.com/Kitware/CMake/blob/v4.4.3/Source/cmProcessOutput.cxx)、
[rulesへのprefix出力](https://github.com/Kitware/CMake/blob/v4.4.3/Source/cmLocalNinjaGenerator.cxx)、
[ログの文字コード](https://cmake.org/cmake/help/v4.4/manual/cmake-configure-log.7.html#text-block-encoding)、
[Ninjaの依存関係検出と言語](https://github.com/ninja-build/ninja/issues/613)。

### MSVC更新後のC1853 (古いPCHの再利用)

`fatal error C1853`で`cmake_pch.cxx.pch`が拒否される場合、以前のコンパイラで作成したPCHが残っている可能性がある。
Issue #711ではC++の`/TP`指定でC++用PCHを使用しており、frontend lint・テスト・buildは成功した後、backendの差分ビルドで停止していた。

`pdg.py build backend` / `build all`はMSVCの`cl.exe`、`c1xx.dll`、`c2.dll`のパスとSHA-256、出力言語`VSLANG`を
`build/msvc-fingerprint.json`に記録する。同じパスでのバイナリ更新も検知し、コンパイラや出力言語が変わった場合は
PCH・object・生成済み依存ライブラリを含む`build/`全体を再生成する。
記録のない既存buildも初回だけ再生成するため、その回は依存関係の復元を含め通常より時間がかかる。
`frontend/dist/`、ソース、project-local `vcpkg/`は保持される。コンパイラと出力言語が同一なら差分ビルドを継続する。

```powershell
uv run scripts/pdg.py build all
```

コンパイラの読み取りに失敗した場合はbuildを削除する前に停止する。
configure成功後に記録するため、コンパイル失敗後の再試行でも同じコンパイラの成果物は再利用できる。
この検知は統合CLI経由のビルドに適用される。CMakeを直接実行して作った成果物やPCH破損を手動で再生成する場合は
`uv run scripts/pdg.py build backend --clean`を使う。

冒頭の`mise install --locked`で出る個人用ツールのlockエラーは別問題であり、上記「miseのLLVMセットアップ」を参照する。
PCHを無効化したりコンパイラを旧版に戻したりする必要はない。

参考: [Microsoft C1853](https://learn.microsoft.com/en-us/cpp/error-messages/compiler-errors-1/fatal-error-c1853)、
[CMake --fresh](https://cmake.org/cmake/help/latest/manual/cmake.1.html#cmdoption-cmake-fresh)。
`--fresh`によるCMakeCache/CMakeFilesの再生成だけでは、下位ディレクトリの古いコンパイラ成果物の破棄を保証できない。

### MSVC Not Found

- Developer Command Prompt for VS 2026 から実行
- または `uv run scripts/pdg.py build backend` を使用

## フロントエンドのデバッグ

### ログファイル

- `log/frontend.log` - フロントエンドログ
- `log/backend.log` - バックエンドログ
- アプリ起動時に自動削除

### フロントエンドの変更が反映されない

```bash
uv run scripts/pdg.py build frontend --clean
```

WebView2キャッシュは自動削除される。

## Issue対応

### 自動セキュリティスキャン

毎日 JST 00:00 実行

### 対応手順

1. `gh issue list --state open` で確認
2. 優先度順に対応 (`priority:critical` > `high` > `medium` > `low`)
3. 修正後、コミットメッセージにまとめる
4. `gh issue close <number>` でクローズ

### Semgrep警告の抑制

```python
# nosemgrep: python.lang.security.audit.subprocess-shell-true
result = subprocess.run(cmd, shell=True)  # Safe: hardcoded paths only
```
