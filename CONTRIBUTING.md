# Contributing

You can help without code: tell us how you work, report a fault, improve a guide or translate. [Start a discussion](https://github.com/ihouissa/vouch/discussions) or [open an issue](https://github.com/ihouissa/vouch/issues/new/choose). The [README](README.md#build-it-with-us) lists good places to start, and we follow a short [code of conduct](CODE_OF_CONDUCT.md).

The rest of this page is for people who want to change the code.

Follow [Start it](README.md#start-it) to install the system tools, Python environment and browser dependencies. Run these checks from the same folder.

```sh
node ui/build.mjs
node --test ui/*.test.mjs
./run test discover -s tests -t .
```

The UI lives under `ui/src`. The Python workspace serves local files, manages sessions and calls the model, estimate, programme and report modules. The warehouse drawing generator is in `tests/drawing_set.py`. The office and sample prices are under `examples`. The checks use temporary folders and fictional inputs.

For a change, describe what a person should see and give a small example. Check quantities with an independent calculation. Add a test for a failure as well as success. For interface changes, try a phone width and a desktop width, both themes and the keyboard. Keep the selected part orange and a new part green.

Use a branch and open a pull request. Include the test commands, results and remaining gaps. Never include actual client files, logs, personal data or local settings. Follow [private reporting](SECURITY.md) for security concerns. By sending it, you agree that it is under the MIT licence.
