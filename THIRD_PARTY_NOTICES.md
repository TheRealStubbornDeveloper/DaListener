# Third-party notices for DaListener local mode

## Native Windows assistant

The Rust desktop uses [Slint](https://slint.dev), version 1.19.1. See the accompanying Slint royalty-free license. Local speech uses Moonshine Voice. The native assistant uses a configurable Chat Completions endpoint for text answers. The desktop package does not bundle LFM or a browser.

The full offline Windows package redistributes these components. The package builder places the complete upstream license texts beside this notice in its `licenses` directory.

## LFM2.5-8B-A1B-GGUF

- Copyright Liquid AI, Inc.
- License: LFM Open License v1.0
- Model and license: https://huggingface.co/LiquidAI/LFM2.5-8B-A1B-GGUF
- Important commercial condition: the license does not grant commercial use to a legal entity with annual revenue of at least USD 10 million unless Liquid AI grants a separate license. Review the complete included license before use or redistribution.

## llama.cpp

- Copyright llama.cpp contributors
- License: MIT
- Source and license: https://github.com/ggml-org/llama.cpp

## Offline retrieval bundle

The native worker bundles the [all-MiniLM-L6-v2](https://huggingface.co/Xenova/all-MiniLM-L6-v2) ONNX embedding model with its tokenizer (Apache License 2.0) for local meeting retrieval. The retrieval stack adds LanceDB and PyArrow (Apache 2.0), ONNX Runtime (MIT) and Tokenizers (Apache 2.0); their package licenses and metadata ship with the bundle.

## Other Python and JavaScript dependencies

DaListener's packaged application includes additional open-source runtime dependencies. Their package metadata and license files remain in the packaged distribution where supplied by their respective projects.

Inbox notes download the unmodified [Qwen2.5-1.5B-Instruct GGUF](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF) (Apache License 2.0) and the official [llama.cpp release runtime](https://github.com/ggml-org/llama.cpp/releases) (MIT) on demand.
