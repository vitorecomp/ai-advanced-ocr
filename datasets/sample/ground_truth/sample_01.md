# Chapter 1: Document Parsing

Optical character recognition converts rendered document pages into structured plain text and Markdown. Reliable evaluation separates image rendering from text extraction.

## 1.1 Core Principles

Every test page is rendered to a raster image before any model inspects it. This ensures all systems perform visual recognition rather than reading embedded text streams.

- Deterministic page manifests track file hashes.
- Failed pages produce empty files and are never omitted.
- Official scorers remain pinned to exact source commits.
