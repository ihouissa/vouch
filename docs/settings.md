# Settings and storage

Use the appearance menu to follow your device or choose light or dark. The browser remembers the choice. On a phone, expand chat to read longer replies. **Hide all panels** gives you the whole model. **Restore panels** brings the controls back.

The default server runs on your computer on port 7842. The workspace stores projects under `.work/sessions`. The browser uses a cookie to select the folder. Changing browser or port can open a different workspace. Conversation excerpts, unsaved rates, unsaved programme settings and unsaved study inputs stay in the tab. Closing the tab clears them, but saved projects stay on disk. Keep the entire session directory private.

The browser keeps the interface files, such as the page script and fonts, and asks the server each time if they changed. After an update, reload the page to get the new version. The server tells the browser not to keep project data in its cache.

The browser needs no AI model. Optional survey readers use `requirements-gis.txt`. The optional read-only assistant uses `requirements-assistant.txt`. Install an optional set with `.venv/bin/python -m pip install -r` followed by its file name. These are separate from the default installation.

For the assistant, use a trusted local client that supports MCP over standard input and output. Set the working folder to the app folder. Use `.venv/bin/python` with the arguments `-m vouch.assistant` and the absolute path of a single trusted test journal. Keep its accompanying files in place. The client can read model totals and source excerpts. It cannot approve or save revisions. Do not connect a client that could send your data elsewhere.
