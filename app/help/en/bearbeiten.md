# process

The stack becomes the finished image – step by step. Every step works on the result of the previous one; on the right you see **before** and **after**, with zoom.

- **skip** leaves a step out. When a step is redone, the later ones are no longer valid.
- If a program is missing (GraXpert, RC-Astro), its step is skipped – the left side then says »skipped – … missing«.
- **recipe: all steps →** applies all of the project's saved settings in a row – ideal for the next, deeper stack.

The order is deliberate: everything up to »denoise« works on the **linear** (still dark) image; only »stretch« makes it visible.

## 1 · choose stack

Which stack are you processing? Each stack keeps its own progress. The **project** remembers the settings as a recipe.

**combine channels** only appears when the project has stacks with different filters – e.g. Seestar nights with IR-cut and with LP, or mono stacks with R, G, B, Ha, OIII, SII.

- The app treats every stack as a building block: mono stack = one channel, colour stack with IR-cut = R, G, B, colour stack with LP/dual-band = Ha (from red) and OIII (from green/blue).
- It suggests the blends that fit: **RGB + Ha/OIII** (natural colours, narrowband boosts the nebulae – with sliders for the amount), **HaRGB**, **RGB**, **SHO** (Hubble palette) and **HOO**. A single LP stack is already enough for HOO.
- **combine →** aligns all building blocks on their star pattern (even rotated, mirrored or at a slightly different scale), crops to the common area and blends – still linear. The result appears above as a stack of its own and goes through all further steps like any other.
- For blends of mono channels and for HOO/SHO, »colour« switches to »neutral background only«, because catalogue colour calibration is meant for the broadband image of a colour camera.
- L (luminance) is not blended in yet.

**mosaic from several projects …** combines finished stacks of neighbouring sky areas, e.g. the two panels of a 2×1 mosaic. Each panel stays a project of its own and is stacked as usual. Here you pick each panel's linear stack (same filter, 10–30 % overlap). The app aligns the panels on the stars in the overlap, matches background and brightness, blends softly and crops to the rectangle with data everywhere. The mosaic becomes a new project (e.g. »propus-tv-geminorum-mosaik«) and then goes through all steps like any stack – best remove the gradient on the whole mosaic.

## 2 · crop

Cuts off the edges left over from aligning the nights – **before** the gradient, so the edges don't disturb the background model. The app finds empty edges itself; »additionally all round« cuts a bit more, e.g. against noisy edges with »whole area«.

## 3 · gradient

**GraXpert** removes brightening from light pollution, the moon and residual vignetting. Its AI model detects the background on its own.

- **subtract** for brightening from light and moon – almost always right. **divide** for vignetting when flats are missing.
- More **smoothing** tends to leave large nebulae alone.

## 4 · colour

Siril finds out by **plate solving** where the image points and calibrates the colours on the stars from the Gaia catalogue (**SPCC**).

- **Sensor** and **filter** named exactly as in Siril; the app suggests the camera from the FITS header.
- Dual-band and quad-band filters have their own settings.
- **neutral background only – no catalogue**: only neutralises the background colour – if no star catalogue is installed or plate solving fails.

## 5 · sharpen

**BlurXTerminator** on the whole, still linear image – it measures on the stars how blurred the image is. That's why it comes **before** separating the stars.

## 6 · separate stars

**StarXTerminator** splits the image into a **starless background** and an image with **only the stars**. Both are stretched separately afterwards – the nebula strongly, the stars gently – and put back together at the end.

## 7 · denoise

**NoiseXTerminator** on the starless background – that way the stars don't get in the way. Better a little less: lost detail does not come back.

Optional **denoise the sky more than the nebula**: the dark sky is denoised more strongly, the detail in the nebula stays.

## 8 · stretch

Turns the dark, linear image into a visible one. At the top you switch between **background** and **stars** – »stretch background and stars« then applies both settings at once.

- Linked stretch across all colours; the colour from step 4 is preserved.
- **background brightness** sets how bright the sky becomes, **shadows (σ)** how deep the black is.
- Stretch the stars gently – otherwise they become big and white.

## 9 · curves

Contrast, brightness and colour with curves.

- **acts on**: everywhere · nebula (bright areas above the threshold) · sky (dark areas below it) · colour (one colour range, e.g. boost teal/OIII without oversaturating the red/Hα).
- **threshold** and **softness** shape the mask; **show mask** colours red what is affected; **automatic threshold** suggests a value.
- **rgb** acts on all colours equally, **red/green/blue** individually, **luminance** on brightness only.
- Click sets a point, drag moves it, double-click removes it. Presets: straight · gentle s · strong s · brighten.
- If the stars were separated, they get their own curve at the top.

## 10 · add stars back

The stretched stars go back into the image.

- **stars** below 1 lets the stars recede and the nebula shine.
- **overlay (screen)**: natural, no blown-out cores – or **add**: stronger, cores turn white faster.
- **overall saturation** acts on the whole image at the end.

## 11 · save

Save the finished image: **TIFF 16 bit** for further work (Photoshop, Affinity), **JPG** for showing, **FITS** for Siril or PixInsight.

For the Photos library, website and print – with title, description and location – continue in »share«.
