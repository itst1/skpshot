# skpshot

**Webページのスクリーンショットを、画素ではなく Chrome 自身の描画命令として保存します。**

[English](README.md)

ふつうのスクリーンショットは画素をすべて保存します。でもブラウザは、その画面を
「この四角を塗る」「このフォントでこの文字を描く」「ここに画像を置く」という短い命令の列から描いています。
skpshot はその命令の列（Chrome の Skia ピクチャ `.skp`）を記録し、見えない部分を捨て、詰めて、
小さな `.shot` ファイル1つにします。見るときは Skia で命令を描き直します。

![Chrome のスクリーンショットと .shot から描き直した画面](docs/compare.png)

*左：Chrome 自身の PNG スクリーンショット（143 KB）。右：[`examples/demo.shot`](examples/demo.shot)（16.8 KB）から描き直したもの。
ページは [`examples/demo.html`](examples/demo.html) です。*

> 実験的なツールで、完成したスクリーンショットアプリではありません。macOS と Chrome で動き、
> 文字と単色が中心のページが得意です。使う前に[注意](#注意)を読んでください。

## 結果

幅 1280 px のウィンドウ、最初の1画面だけ。「同じ画素」は、同じ瞬間の Chrome のスクリーンショットと比べた割合です。

| ページ | PNG | 可逆 WebP | `.shot` | 同じ画素 | 差が 24/255 以内 |
|---|---:|---:|---:|---:|---:|
| `examples/demo.html` | 143 KB | 84 KB | **16.8 KB** | 86.1 % | 99.99 % |
| 日本語版 Wikipedia の記事 | 229 KB | 96 KB | **16.9 KB** | 96.0 % | 99.90 % |
| python.org | 152 KB | 106 KB | **88 KB** | 72.8 % | 98.65 % |
| MDN のドキュメント | 159 KB | 51 KB | 108 KB ✗ | 98.8 % | 99.94 % |

Mac に入っているフォントを使う文字中心のページは、可逆 WebP の 5〜10 分の 1 になります。
Webフォントを使うページは、フォントの必要な部分を中に持つため、WebP より**大きく**なることがあります（MDN の行）。
違いの多くは、文字やグラデーションの縁のなめらかさ（アンチエイリアス）です。

## 仕組み

1. **取り込み** – `capture.mjs` が `--enable-gpu-benchmarking` 付きのヘッドレス Chrome を起動し、
   DevTools プロトコル経由で、合成レイヤーごとの `.skp` を書き出させます（`chrome.gpuBenchmarking.printToSkPicture`）。
   Chrome 自身のスクリーンショット、レイヤーの位置（`LayerTree`）、ページの全文字も保存します。
2. **フォント** – Mac に入っているフォントは名前だけ保存します。Webフォントは実際に描いた文字だけに削ります
   （fontTools、グリフ番号はそのまま）。フォント表は全レイヤーで共通です。
3. **画像** – 画面上で占める画素数まで縮め、小さくなるなら可逆 WebP にします。
4. **見える部分だけ** – ウィンドウの外や、上の不透明なレイヤーの下に隠れる命令を捨てます。
5. **詰める** – 同じ塗り方をまとめ、フォントから計算できる文字位置を省き、座標を 1/64 px（図形は 1/1024 px）に丸め、
   単純な移動を短くし、図形の集まりは画像の方が小さければ画像にします。
6. **まとめる** – 全レイヤーのデータを種類ごとに並べ直し（命令は命令、文字は文字）、xz で1回だけ圧縮します
   （`brotli` コマンドがあり、そちらが小さければ brotli）。

見るときは 6 → 2 を逆にたどり、skia-python で全レイヤーを描きます。

## インストール

macOS、Google Chrome、Node.js 22 以上、Python 3.11 以上、Xcode コマンドラインツール（`swiftc`）が必要です。

```bash
git clone https://github.com/itst1/skpshot.git
```

```bash
cd skpshot && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

初回の実行時に、入っているフォントを PostScript 名で探す小さな Swift のツール（`lib/fontpath`）をビルドします。

## 使い方

```bash
.venv/bin/python skpshot.py capture https://example.com page.shot
```

```bash
.venv/bin/python skpshot.py view page.shot page.png
```

| コマンド | 内容 |
|---|---|
| `capture URL OUT.shot [--size 1280x900] [--keep DIR]` | ヘッドレス Chrome でページを開いて保存。`--keep` で取り込んだ元データを残す |
| `save CAPTURE_DIR OUT.shot` | `node capture.mjs URL DIR [W H]` で先に取り込んだものを保存 |
| `view IN.shot OUT.png` | `.shot` を PNG に描き直す |
| `compare A.png B.png` | 同じ画素の割合 |

別の Chrome を使うときは `CHROME=/path/to/chrome`、ページの表示を長く待つときは `WAIT_MS`（既定 6000）を指定します。

## 注意

- **同じ Mac で見る前提です。** 入っているフォントは名前だけ保存するので、同じフォントがある Mac で見る必要があります。
- **Chrome だけ**、それも Chrome が自分で描く部分だけです。ブラウザの枠、カーソル、ほかのアプリ、動画は入りません。
- **Skia のバージョン。** Chrome はピクチャ形式 110 で書き、skia-python 144.1 は 109 まで読めます。番号を書き換えて読んでいるので、
  今の Chrome では動きますが、将来の Chrome で動かなくなるかもしれません。
- 拡大縮小や回転のある合成レイヤーは、位置だけを使います（警告が出ます）。
- 画素単位で完全に同じではありません。アンチエイリアスやグラデーションのディザが少し変わります。

## ライセンス

MIT。
