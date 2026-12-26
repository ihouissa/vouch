# How a change reaches the outputs

The warehouse example starts with eight generated drawings. The office uses a measured plan and explicit level choices. Both examples run on your computer.

```mermaid
flowchart TD
    A[Drawing files and references] --> B[Read dimensions and check conflicts]
    B --> C[Saved model]
    C --> D[Chat request or edited input]
    D --> E[Preview model and drawings]
    E --> F[Review quantities, cost and finish date]
    F -->|Discard| C
    F -->|Approve| G[New revision]
    G --> H[Export for review]
    G --> D
```

The reader keeps the sheet and location of a value. If two sources disagree, check the originals and record the reason for your choice. A preview uses the current saved revision. If the saved revision changes, reload it and check the proposal again.

The local journal keeps earlier revisions. Undo creates another revision. Previously downloaded files stay as they were. Start with [a source check](sources.md) or [a warehouse change](changes.md).
