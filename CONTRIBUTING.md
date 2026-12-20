# Contributing

Problems, ideas and corrections are welcome, in English or German.

- **Something does not work:** [open an issue](https://github.com/wurstkuchl-dev/EifelRP/issues/new/choose). Most helpful are the steps that lead to the problem and the text from the console window. Remove your Windows user name from it.
- **Does it also happen in the original EifelRP?** Then the fix helps more people [there](https://github.com/stralec/EifelRP). Please mention it in the issue.
- **Larger changes:** please open an issue first, so nobody does the work for nothing.

## Run and test

There is nothing to build. Clone the repository and start the server with a simulated drive:

```bat
python backend\server.py --demo --no-beep --port 18799
```

Then open `http://127.0.0.1:18799/phone.html`.

- **Demo mode has its own save.** It writes to `data/eifel_rpg_demo.db` and `data/pois_demo.json`, never to `data/eifel_rpg.db`. Settings in `data/extras.json` are shared.
- **Do not start a second phone overlay next to the game.** Both would move the same window. The command above opens no overlay.

## Rules for changes

- **Keep our code in our own files** where possible. That makes it easier to take over new versions of the original.
- **Read only:** nothing may write to the game or change its files.
- **No new Python packages** for the server, it uses the standard library only.
- **Texts in the code are English.** The program evaluates some of its own texts, so translate only where they are displayed.
- **Batch files:** ASCII characters and Windows line endings (CRLF).

## Translation

| What | File |
| :--- | :--- |
| Phone and dashboard | `frontend/js/lang_de.js` |
| Console messages | `backend/console_de.py` |
| GPS voice | `tools/gps_voice_de.py`, instructions are at the top of the file |

To find missing German texts, open the phone in a browser, click through the screens and run `EifelDE.missing()` in the browser console. Names that should stay as they are show up there too.

## Files of this edition

| File | Task |
| :--- | :--- |
| `backend/extras.py` | Version, language and switches |
| `backend/driving_record.py` | Regular guests and insurance, all values are at the top |
| `backend/console_de.py` | German console messages |
| `backend/update_check.py` | Notice about new releases |
| `backend/single_instance.py` | Prevents a second EifelRP |
| `backend/webview_fit.py` | Fix for Windows display scaling |
| `frontend/js/extras.js` | Extra settings and the insurance card |
| `frontend/js/lang_de.js` | German interface |
| `frontend/vr.html`, `frontend/js/vr_mode.js` | View for VR |
| `start_vr.bat`, `tools/openkneeboard_setup.py` | VR start and setup |
| `tools/gps_voice_de.py` | Creates the German voice clips |

Everything else comes from the original, with small changes in a few places.

## Release

1. Raise `EDITION_VERSION` in `backend/extras.py`: version of the original plus our own number, for example `0.3.0.2`.
2. Add the changes to `CHANGELOG.md`.
3. Run `python tools/build_release_zip.py`. The ZIP ends up in `dist` and never contains a save.
4. Create a GitHub release with the tag `v` plus the version, and attach the ZIP. The update notice reads this tag.

## License

By contributing you agree that your contribution is released under the [MIT License](LICENSE).
