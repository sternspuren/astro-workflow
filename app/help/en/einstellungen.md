# settings

All settings apply to this computer. Nothing is stored until you click **save**.

## places

Four places with clear jobs:

- **inbox**: new captures arrive here, e.g. from NINA after every night. The app watches it.
- **raw data**: all captures per object and night, unchanged and verified – your backup. A NAS is a good place. Nothing is edited here.
- **working set**: local on your SSD. A copy of the projects that aren't finished yet – review, BXT, blink and stacking run fast here, without the network.
- **archive**: finished projects (stacks, masters, final images).

Tip: if inbox and raw data are in **the same share** on the NAS, storing moves files directly instead of copying them through your computer. On Windows enter NAS folders as a drive letter (`Z:\astro`) or network path (`\\nas\astro`).

## language

Deutsch or English. Takes effect after restarting the app – interface, help and suggested texts.

## programs

- **Siril** 1.4 or newer (siril.org) – **required**: calibration, stacking, colour calibration.
- **GraXpert** (graxpert.com) – optional: gradient removal.
- **rc-astro** (BlurXTerminator, NoiseXTerminator, StarXTerminator, licensed) – optional.

The app finds the programs on its own. If they live somewhere else, enter the path here. If an optional program is missing, its steps are skipped.

## share

What appears in the title, description and seal of your images:

- **photographer**, **seal text** (e.g. your website – empty = no seal), **photos album** (Mac only).
- **home location**, **home coordinates** and **radius**: if a capture site lies within this radius, the app uses your place name instead of exact coordinates. The coordinates stay on this computer.

## rules

- **a night starts at**: captures before this time count towards the previous night – so a session past midnight stays in one folder. The local time at the telescope counts.
- **calibration library**: darks and bias are stored by camera, gain, offset, temperature and exposure.
