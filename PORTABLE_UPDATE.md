# Portable Windows updates (V48 candidate)

This is a development candidate, not a release approval. Windows recipient
acceptance, actual model inference, and Minecraft Education remain unverified.

## Publisher (one Windows QA build per release)

1. Run the existing RUN_WINDOWS_NATIVE_QA.bat on the exact release source.
   Keep the successful WINDOWS_NATIVE_QA.json and its original ZIP together.
2. Publish the existing source-release ZIP and STUDIO_RELEASE.json to the
   explicitly trusted update folder using the existing source-release process.
   Only publish from the same release source as the Windows QA.
3. From the development checkout, attach the exact QA-accepted runtime:

```powershell
py -3.13 -m app.portable_publish "C:\TrustedFeed" "C:\QA\WINDOWS_NATIVE_QA.json"
```

The publisher copies the ZIP without modifying it, emits a small path-free QA
summary, and replaces STUDIO_RELEASE.json last. The receiver verifies the
fingerprint against extracted release source. Different existing portable
assets are refused rather than overwritten. Synchronization can still deliver
files out of order; no runtime is adopted until the required hashes match.

## Recipient

Use a bootstrap that includes the updated AUTO_UPDATE_STUDIO.ps1 and
OPEN_MAB_STUDIO.ps1. Older bootstrap copies do not understand this new route.
On first setup, choose a folder controlled by a trusted publisher with
SET_STUDIO_UPDATE_FOLDER_ONCE.bat. This is an explicit executable trust decision,
not a signature or public software-distribution trust mechanism.

For ordinary starts, use OPEN_MAB_STUDIO.bat. New portable updates do not
rebuild Python/VTK or require the Python interpreter on the recipient.
Publisher QA is distinct from recipient compatibility. The packaged EXE runs a
one-time synthetic native-render self-check before the normal GUI start.
Only after the normal launch succeeds does the existing updater select the
new source. A failed update uses the prior accepted source when available.
If no previously working version exists, a failed first setup cannot roll back.

Source-only updates retain their existing local Windows QA route (and its
Python requirements). An automatically discovered feed does not enable
the portable executable import route. No model is installed or loaded by
this update flow. Third-party distribution rights, compatible Windows GPU
drivers, local model setup, and genuine end-to-end generation still need
separate confirmation.
