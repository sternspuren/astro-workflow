# import

This is where new captures enter the app. It checks them, reads the FITS header to work out what each file is (object, night, camera, filter, light/flat/dark/bias) and stores everything neatly in the **raw data** – your backup, where nothing is ever edited.

**↺ start over** (bottom left) clears »import« and resets the other phases. Files in the inbox and in the raw data are not touched.

## 1 · choose sources

Where do the new captures come from?

- **inbox**: the folder NINA (or you) moves the files into after each night. The app watches it and shows how many images, ZIPs and other files it contains.
- **more sources**: ZIP files (e.g. from Starfront or the Seestar app), folders or single files – just drag them into the field or use »+ zip file« / »+ folder«.

If the inbox can't be reached (NAS off, Wi-Fi gone), the app says so instead of freezing. You can still use additional sources.

## 2 · check & unpack

ZIP files are unpacked into the working folder, and the **checksum of every file** is verified. A damaged ZIP is shown in red.

**Important:** only delete captures on the telescope or in the cloud once everything here is green.

## 3 · detect & assign

The app reads the FITS header of each file and forms **groups** – per object, night, device, type and filter. All you do is check the assignment:

- **goes to**: an existing object, a new project, the calibration library (darks, bias) or »don't import«.
- Select several rows (⇧ / ⌘) and change one of them – the choice applies to all selected rows.
- **Notes** flag anything unusual: offset too low (pixels at 0), cooling target not reached, a »bias« with flat exposure time (recognised as a flat-dark).
- **Duplicates**: images already in the raw data are recognised by capture time, exposure, camera and size. Groups that are complete duplicates are skipped automatically.

A »night« is the date of the evening. Captures after midnight still belong to the same night (cut-off time in settings).

## 4 · store

The groups go into the raw data, sorted by object and night:
`10_objekte/<object>/rohdaten/<night>_<device>/lights_<filter>/`

- If inbox and raw data are on **the same NAS**, files are moved directly – instantly.
- Otherwise each file is **copied and verified by checksum** before the original is removed.
- Optionally the app also copies lights and flats into the **working set** on your local SSD, so review and stacking run fast without the network.
- Storing continues in the background while you work in another phase – it even survives a restart.

Then carry on with **open in review →**.

**Nothing new?** If all images are already in the raw data, the button says **»tidy up inbox →«**: zip files go to the trash, unpacked copies are removed, and with »move« the duplicate originals in the inbox as well. If the drive has no trash (typical for a NAS), they go into the folder »_papierkorb astro workflow« at the top of the drive – delete them there by hand.
