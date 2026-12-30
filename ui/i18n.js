// Pilgrim Garage — English strings in one table.
window.I18N = {
  en: {
    appName: 'PILGRIM GARAGE',
    tagline: 'Dying Light 2, The Beast & Dying Light 1 save editor for retail PS5 and PC',
    modifiedNotice: 'Modified version of Save Garage — not the official Save Garage.',
    riskNotice: 'Edited saves may be flagged in online or co-op play. Keep edited saves offline / single-player. There is no ban guarantee. Back up your saves.',
    nav: { connect: '1 · Connect', signin: '2 · Sign in', pair: '3 · Pair', download: '4 · Download', edit: '5 · Edit', send: '6 · Send back', library: 'Saved Saves', safety: 'Safety / About' },
    common: { search: 'Search for PS5', working: 'Working…', cancel: 'Cancel', refresh: 'Refresh', openFolder: 'Open folder', edit: 'Edit', putBack: 'Put the originals back', apply: 'Apply', undo: 'Undo last change', save: 'Save edits', export: 'Export edited .sav', reset: 'Discard changes', fixCrc: 'Fix CRCs', choose: 'Choose', close: 'Close' },
    connect: {
      title: 'Connect to your PS5',
      help: 'Make sure your PS5 and this computer are on the same home network (not guest Wi-Fi) and that the PS5 is on the home screen. We search for it on your local network only.',
      empty: 'No PS5 found yet. Check: same network, Private network profile, firewall allows TCP 1004-1005 and UDP 1006, IPv6 enabled on the adapter.',
      found: 'Console', firmware: 'System software', paired: 'Paired', unpaired: 'Not paired', select: 'Select',
      unknownFw: 'Unknown firmware',
      pcTitle: 'Or open a PC .sav file (offline)',
      pcHelp: 'Drop a Dying Light 2 / The Beast / Dying Light 1 .sav here, or choose a file. PC editing needs no network.',
      pickPc: 'Choose .sav file'
    },
    signin: {
      title: 'Sign in to GarlicSaves',
      help: 'Pilgrim Garage uses GarlicSaves to decrypt and re-encrypt PS5 saves on real worker consoles. It never asks for your PSN password, 2FA code or PSN cookies.',
      start: 'Sign in', code: 'Enter this code on garlicsaves.com:', link: 'Open garlicsaves.com', waiting: 'Waiting for approval…',
      signedIn: 'Signed in as', signOut: 'Sign out (remove credential)', denied: 'Sign-in was denied.', expired: 'The code expired. Ask for a new one.', rate: 'GarlicSaves asked to slow down. Please wait and try again.',
      check: 'Test connection to GarlicSaves', checking: 'Checking garlicsaves.com…', checkOk: 'GarlicSaves is reachable (public stats; no key sent).', checkFail: 'Could not reach GarlicSaves:', stats: 'Public stats'
    },
    pair: {
      title: 'Pair with your PS5 (once per console)',
      help: 'On your PS5 open Settings → System → System Software → Data Transfer, then choose "Pilgrim Garage Pairing". Keep this window open. Pairing waits up to 5 minutes.',
      start: 'Start pairing', forget: 'Forget pairing',
      firewall: 'If the PS5 cannot find this computer: allow inbound TCP 1004-1005 (control/data) and UDP 1006 (discovery) on the local network, and enable IPv6 on the adapter connected to the PS5.',
      timeout: 'Pairing timed out. Check the firewall/network hints and try again.',
      needSignIn: 'Sign in to GarlicSaves first (step 2). Pairing needs the PS5 Data Transfer keys from GarlicSaves (ppr_derive).',
      goSignIn: 'Go to Sign in',
      signedInAs: 'Signed in to GarlicSaves as',
      kernelNote: 'Pairing runs the local listener on UDP 1006 and TCP 1004. If the PS5 cannot find this computer, allow those ports on the local network.'
    },
    download: {
      title: 'Download your save from the PS5',
      steps: ['Save your game on the PS5, then go to the PS5 home screen.', 'Click Download.', 'When the PS5 asks, hold its power button about a second and release. The console restarts into transfer mode, then restarts again when finished.'],
      start: 'Download', needPower: 'PS5 approval: when the console asks, hold its power button about a second and release.',
      accounts: 'This PS5 has Dying Light saves for several accounts. Which one?',
      files: 'Decrypted files', none: 'No files yet', progress: 'Save file', layout: 'Layout discovery', openEditor: 'Continue to Edit',
      originalKept: 'The untouched encrypted original is stored on this computer before anything is decrypted. You can always send it back with "Put the originals back".'
    },
    edit: {
      title: 'Edit your save', noOpen: 'Open a PC .sav or download a PS5 save first.',
      tabs: { skills: 'Skills', inventory: 'Inventory', unlockables: 'Unlockables', segments: 'Segments', fields: 'Fields', changes: 'Change log' },
      base: 'Base skills', legend: 'Legend skills', level: 'Level', seed: 'Seed', amount: 'Amount', durability: 'Durability', id: 'Item ID', swap: 'Swap ID',
      searchItems: 'Filter items by name…', allRows: 'All tabs',
      searchFields: 'Filter fields by name…', allGroups: 'All groups', field: 'Field', value: 'Value', fieldsHint: 'These games expose editable fields grouped by class/category. Change a value, click Apply (or Save edits). Unproven fields stay as the game wrote them.', unlockNote: 'Unlockables are read-only (not proven editable).',
      segments: 'SGDS / SGDD segments', offset: 'Offset', type: 'Type', size: 'Size', crc: 'CRC', status: 'Status', ok: 'OK', mismatch: 'MISMATCH', skipped: 'skipped',
      changes: 'Every change is listed here.', noChanges: 'No changes yet.', saveFirst: 'Save edits before sending back.',
      verified: 'Length unchanged · CRCs OK', unverified: 'Verification problem', parser: 'Parser', version: 'Version', gzip: 'gzip', crc: 'CRC',
      buckets: 'Progression', bucketsHint: 'Traversal (parkour) and Combat: level 1–25, points 0–330500. Inhibitors: 0–156 points (level = points + 1); max 156 = health 26 + stamina 26. LegendPoints: level 1–300, points 0–11118000 (legend skills are editable separately when their records exist). Other counters are read-only. Saving progression counts as a change and needs a new Prepare (1 GarlicSaves encrypt job).', hint: 'Change a value, then click that row\'s Apply — or just click Save edits (it applies pending field changes first). The Change log tab lists every recorded change.', skillsHint: 'Values 0–32767. Base and legend skills are stored in the save.'
    },
    send: {
      title: 'Send your edited save back to the PS5',
      step1: 'First, DELETE the Dying Light save on your PS5: Settings → Saved Data and Game/App Settings → Saved Data (PS5) → Delete. The transfer never overwrites an existing save, so the old one must be gone before you send.',
      step2: 'On the PS5 open Data Transfer, pick "Pilgrim Garage", then Start Transfer. Do not press the console\'s power button during the transfer.',
      prepare: 'Prepare encrypted save (uses 1 GarlicSaves encrypt job)', prepared: 'Encrypted replacement is ready.', checkbox: 'I deleted the Dying Light save on my PS5',
      send: 'Send save to PS5', restoreTitle: 'Restore the untouched original save', restoreHelp: 'This re-sends the original encrypted save from the library for the same account. Delete the Dying Light save on the PS5 first.',
      firmwareBad: 'Send back is refused on PS5 system software 14.40 (reported broken). Download and edit still work.',
      noAccount: 'No PSN account ID was found in this download; encrypting is not possible.',
      staleTitle: 'OLDER DOWNLOAD',
      staleHelp: 'This is Download {m} of {n}. A newer download exists: Download {k}. Open Download {k} in Saved Saves to edit and send the current PS5 save.',
      allowStale: 'Use this older download anyway',
      openFirst: 'Download and edit a PS5 save first.'
    },
    library: {
      title: 'Saved Saves', empty: 'No saves yet. Connect your PS5 or drop a PC save file here.',
      source: 'Source', created: 'Downloaded', titleId: 'Title', owner: 'Account', status: 'Status', files: 'Files',
      statuses: { downloaded: 'Original kept', edited: 'Edited', sent: 'Sent back', unsupported_layout: 'Unrecognised layout' },
      ps5: 'PS5', pc: 'PC', restoreDone: 'Original restored', editedAt: 'Edited',
      latestBadge: 'LATEST DOWNLOAD', olderBadge: 'OLDER DOWNLOAD',
      olderWarn: 'A newer download exists: Download {n}. Open Download {n} to edit and send the current PS5 save. This is Download {m}.',
      versionHistory: 'Version history', modifications: 'Modifications', noMods: 'No edits saved in this download.',
      editLatest: 'Edit latest download', openOlder: 'Open older download',
      tDownloaded: 'Downloaded', tEdited: 'Edited', tPrepared: 'Prepared encrypted save', tSent: 'Sent to PS5', tRestored: 'Original restored'
    },
    safety: {
      title: 'What leaves this computer', subtitle: 'Network calls go only to garlicsaves.com and your PS5 on the local network. Nothing else.',
      credentials: 'Remove GarlicSaves credential', removed: 'Credential removed.', notSignedIn: 'Not signed in.'
    }
  }
};
