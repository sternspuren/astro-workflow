# stack

**Siril** aligns the prepared frames and combines them – one stack per filter, all selected nights together. The basis are the frames after »calibrate & bxt« and »fine sorting«.

When a new night is added later, everything is stacked together again. The old stack stays for comparison.

## 1 · choose nights

Pick the project, then tick the nights that go into the stack. Each night shows how many frames are ready and whether it has been fine-sorted.

- **weighting**: »by star quality« (sharper frames count more) or »all equal«.
- **framing**: »common area« (clean edges, slightly smaller) or »whole area« (larger, noisier edges).

## 2 · stack

Siril works in stages: link frames, find stars and register, apply registration, combine (with outlier rejection against satellites and planes). The current stage is shown on the left.

**cancel** stops Siril. The originals are never changed.

## 3 · result

The project's finished stacks with frame count and total exposure. The preview is in colour and stretched automatically – the stack itself stays linear.

- **save as …** FITS 32 bit (original, linear), TIFF 16 bit (linear, for further processing) or JPG (stretched automatically, for viewing).
- **in finder** opens the folder.
- **next: process →** takes the stack over.
