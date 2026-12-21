# review

Here a project's captures are prepared and the bad ones rejected. At the top you choose the **project** and the **night** – »all nights« processes everything new as one package.

The marks in front of each night show its state: ● new · ◐ prepared · ✓ reviewed · ✓✓ stacked.

Rejected images always go to your computer's **trash**, never straight into oblivion. Which ones and why is listed in »aussortiert.txt« in the respective folder. The originals in the raw data stay untouched anyway.

## 1 · check calibration

For every group of lights the app checks: are there matching **darks, flats and bias** – and are they OK?

- **Darks and bias** come from the calibration library (matching camera, gain, offset, temperature, readout mode).
- **Flats and flat-darks** come from the folder of the same night. Flats that are clearly brighter, darker or different from the rest (twilight, a cloud) are flagged and can be rejected.
- Seestar images are already calibrated by the device.

✓ ready · ! check · ✕ missing. You can carry on even if something is missing – the result will just be worse.

## 2 · rough sorting

Only the **obvious cases**, before any processing: clouds or haze, almost no stars, star trails, double stars (wind, vibration).

Slightly deformed stars stay in – BlurXTerminator often fixes them. Ticked images get rejected, **untick = keep**.

## 3 · calibrate & bxt

**Siril** calibrates the kept lights with darks and flats and debayers colour images. Then **BlurXTerminator** corrects the stars in every single frame – optional.

- **correct only** (recommended for single frames): fixes deformed stars, no sharpening.
- **sharpen and correct**: additional sharpening – rather for the finished stack, which »process« does later.
- Without RC-Astro, frames are only calibrated. That is perfectly fine for stacking.

Several nights run as one package with a common progress bar. Nights that are already prepared are skipped. Everything runs in the background; the results are stored next to the originals.

## 4 · fine sorting

Now it's time to measure and **blink**: the app measures star count, sharpness (FWHM), star shape, background and signal in every frame and assigns a **quality** score.

- On the left the **Keep** list, below it **Rejected** – sortable by every column.
- **Noticeable** means one value differs clearly from the rest of the night (double stars, trailing, blurred, clouds/haze, weak signal, bright background).
- **Reject automatically**: »Reject noticeable«, »Worst x %« or by a measurement with a limit.
- **Same brightness**: show all frames with the same stretch – clouds and twilight stand out immediately.

Blinking works **per night**, so quality is compared within one night. Rejecting only **marks** images – across several nights, too. At the end all marked images go to the trash at once.

### Keyboard
- ↑ ↓ ← → previous / next image · **X** reject / restore · **Z** undo · **Tab** switch list
- **Space** play / pause · **+ −** zoom · **0** fit · **1 2 3** = 100 / 200 / 300 %
- Shift + arrows moves the view · double-click: 100 % ↔ fit
- Trackpad: two fingers pan, pinch or ⌘ + scroll zooms

## 5 · on to stacking

All marked images go to the trash, the nights count as **reviewed** – on to »stack«.
