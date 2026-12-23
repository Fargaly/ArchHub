# Changelog

## Next build

- Revit code an agent runs is judged by what it did: a delete, save, sync or close is rolled back or stopped and comes to you as one Approve card with counts; plain edits run with no card. Allowed for Revit/Max code means you trust that agent with your model; ArchHub catches mistakes (deletes, saves), not a deliberately hostile script.
- 3ds Max: an agent's delete, save or reset is rolled back and refused, with no card ("3ds Max can't undo this safely through ArchHub yet; do it in Max yourself or split the script"), until a later update re-adds an approval tied to the exact scene and objects. Plain edits still run.
- Revit: an approval that no longer matches the run (another model, a model that changed or was reopened, another script, or an approval already used) runs nothing at all; the run is held and you are asked again.
- WhatsApp connects only as a linked device; the Meta Cloud API (WhatsApp Business) route is removed (D-075).
- WhatsApp: link your own WhatsApp to ArchHub as a linked device on your PC (scan a QR in WhatsApp > Linked devices), more than one number, chat and group names, chat search and older history without a new scan. Agents act on WhatsApp only on your own request; a 🤖 reaction on a message asks ArchHub to answer it. Link credentials are encrypted at rest and the link key is held by your ArchHub account, not the PC. Agent output can never renew its own permission to send.
- Your work follows your account: registered workspaces, Workshop tasks, your Look and Connections settings and wrapped connection keys reach any PC where you sign in with the same email. Sync .archhub files defaults to ArchHub account; Off, Office server, OneDrive and Google Drive remain. A workspace folder a PC does not have shows as unavailable.
- ArchHub on your phone: open api.archhub.io/studio on any phone or browser and sign in with the same account. It is the same ArchHub, carried from a PC where ArchHub is open (no port opened on the PC): Home lists your sessions, a session opens on its thread, the same Approve cards, and Notify this phone (Settings > Connections > Phone and cloud) for "Needs you" and "Task finished". The separate api.archhub.io/m page is gone and opens the Studio.
- Home keeps its rails again: the strip, the left dock (Workshop, Library, Map) and the right dock (Inspector) sit around the approved board.
- BABOOM thinks with ArchHub's own agent loop: every ArchHub tool on any model you choose, and when a model does not answer (or its sign-in has expired) the next one takes over. The packaged Goose runtime is gone; Goose is still one of your installed agents.
- BABOOM: his right-click menu follows the design (Message an agent, Home, Workshop, Canvas, Automate, Docs, Approvals waiting, Run this task, Stay where I put you, Do not disturb, BABOOM settings); his panel shows a card for everything his badge counts and his whole answer, with credential shapes redacted.
- Every model gets the same agent tools: shell, files, web and memory.
- Share a session with a second ArchHub account by email, as viewer or editor.
- Improve this skill: a skill can improve itself on Run; a new version is promoted only through the Approve card.
- The delete guard asks instead of refusing; empty folders and pushes to your own repository run without a card.
- Updates: agent hook runs no longer postpone an update forever.
- archhub.io and api.archhub.io send security headers.
- Docs, website and Cockpit now describe Approved up front, Approve all, phone approvals, account portability and BABOOM's own window as the app behaves.
- Only your own Approve decides (D-085): an agent can no longer approve a card for you. An approval you gave that an agent had not used yet when ArchHub closed or updated needs a fresh yes: Home shows one notice listing them, and each agent asks again once. While ArchHub is closed, an action that needs your approval says "Open ArchHub to approve". An agent can't approve by accident or through ArchHub's tools; only a deliberately forged broker running as your Windows user could.
- The gate's cross-vendor reviewer runs on a fixed model with up to 20 minutes per review, so a default-model change can't block or pass it.

## 20261222-0928-b7d895b

- Published build 20261222-0928-b7d895b (source b7d895b).
- Installer SHA-256: `37b77c22ca72a84fea9b726d248c40bfc72b78c3cdd8e971f4744693ac259153`.
- Built at 2026-12-22T05:28:17Z.

Source: b7d895bd.

## 20261221-1752-7835bf2

- Published build 20261221-1752-7835bf2 (source 7835bf2).
- Installer SHA-256: `0d86f12551530010664feec2efb0db12426b2335b8b4cb0a24b676f50ed7a6c1`.
- Built at 2026-12-21T13:52:15Z.

Source: 7835bf2f.

## 20261221-1641-16ef4e8

- Published build 20261221-1641-16ef4e8 (source 16ef4e8).
- Installer SHA-256: `8d66f0537a15bd442b3a8c0cc6e29fea976cc575b94e115aacde9f419c64a573`.
- Built at 2026-12-21T12:41:23Z.

Source: 16ef4e82.

## 20261221-1440-4bdcd3c

- Published build 20261221-1440-4bdcd3c (source 4bdcd3c).
- Installer SHA-256: `d47707a166a4a31901b30fed971430715523ca90f6549c7408b421d905feae24`.
- Built at 2026-12-21T10:40:25Z.

Source: 4bdcd3ca.

## 20261221-1159-2e60dd4

- Published build 20261221-1159-2e60dd4 (source 2e60dd4).
- Installer SHA-256: `4e73b93e059ac4557c7f21649131ed13f29d77b7e6485ee430e995f93877748d`.
- Built at 2026-12-21T07:59:39Z.

Source: 2e60dd40.

## 20261221-1004-cf795f0

- Published build 20261221-1004-cf795f0 (source cf795f0).
- Installer SHA-256: `63c81108d1ee755cbcc29c261b225cf9ff324f6ff9fca28904f2929327f75694`.
- Built at 2026-12-21T06:04:14Z.

Source: cf795f04.

## 20261218-1132-3deccf4

- Published build 20261218-1132-3deccf4 (source 3deccf4).
- Installer SHA-256: `d8ab79f4dd93a783bd46bc69223851cd56792b11b9c53cdc207022b9b9603045`.
- Built at 2026-12-18T07:32:05Z.

Source: 3deccf4a.

## 20261217-1340-dd187e7

- Published build 20261217-1340-dd187e7 (source dd187e7).
- Installer SHA-256: `969e92072b15cc0958aba62abd2849f6fc0b35a181680a7b1c1686f0f671ae7f`.
- Built at 2026-12-17T09:40:23Z.

Source: dd187e74.

## 20261217-1142-c9c5001

- Published build 20261217-1142-c9c5001 (source c9c5001).
- Installer SHA-256: `f6317c144f2b2305b90a52ca0572b97725ea3c12065ec1d168a4b45395932ff0`.
- Built at 2026-12-17T07:42:16Z.

Source: c9c5001d.

## 20261217-0938-013fbbb

- Published build 20261217-0938-013fbbb (source 013fbbb).
- Installer SHA-256: `1cdf5b31dd0fb3b03559700676006219e06c274b856557db74032151126bed6b`.
- Built at 2026-12-17T05:38:15Z.

Source: 013fbbb1.

## 20261216-2327-1525f5c

- Published build 20261216-2327-1525f5c (source 1525f5c).
- Installer SHA-256: `9555584a9cfb90772158a42737b22463871b0e18276a9b2cd2d22eadf7cdcac5`.
- Built at 2026-12-16T19:27:16Z.

Source: 1525f5cc.

## 20261216-1455-3ec0beb

- Published build 20261216-1455-3ec0beb (source 3ec0beb).
- Installer SHA-256: `b21edac93c70b668b1f9792f6b3bb5bd488083b8e4ca7afd8277d4a9c522ad2c`.
- Built at 2026-12-16T10:55:57Z.

Source: 3ec0beb1.

## 20261216-1219-84ee8d6

- Published build 20261216-1219-84ee8d6 (source 84ee8d6).
- Installer SHA-256: `c775b62115010edc8e528733793b40a588c87d5f7678d57fcfd913762ca4d966`.
- Built at 2026-12-16T08:19:22Z.

Source: 84ee8d65.

## 20261216-0858-70798c5

- Published build 20261216-0858-70798c5 (source 70798c5).
- Installer SHA-256: `d851509507ecf9be704574fad64f6a53ea0cde1778b1a3bd359fdc224db4647b`.
- Built at 2026-12-16T04:58:08Z.

Source: 70798c55.

## 20261215-1440-c46d447

- Published build 20261215-1440-c46d447 (source c46d447).
- Installer SHA-256: `30ebd01a8edd3d853e7c454de07f933f7b158fe3d3f6d747c099b95331ef0c36`.
- Built at 2026-12-15T10:40:24Z.

Source: c46d447e.

## 20261215-1115-5970951

- Published build 20261215-1115-5970951 (source 5970951).
- Installer SHA-256: `b4cdadce32a939315542727b5f37ce47dcfc9086699f1ccc33908828aebb2258`.
- Built at 2026-12-15T07:15:42Z.

Source: 59709519.

## 20261214-1347-759107d

- Published build 20261214-1347-759107d (source 759107d).
- Installer SHA-256: `b1cc6266aea798dfc37dd02c80a30a4f729b6d8cbc0ee29d1e7b5b4e4f380a4d`.
- Built at 2026-12-14T09:47:58Z.

Source: 759107de.

## 20261207-1836-0b5c1c3

- Published build 20261207-1836-0b5c1c3 (source 0b5c1c3).
- Installer SHA-256: `718c9e090da5d91c1d7d006c8b937133a56dc7cf00b85f5e25e92271916fae8d`.
- Built at 2026-12-07T14:36:32Z.

Source: 0b5c1c3d.

## 20261206-2232-b0fad45

- Published build 20261206-2232-b0fad45 (source b0fad45).
- Installer SHA-256: `54d8e8e172f105be0c155c7240353429898394d540126eaed83c68463ca2d38a`.
- Built at 2026-12-06T18:32:18Z.

Source: b0fad451.

## 20261205-1421-28687bb

- Published build 20261205-1421-28687bb (source 28687bb).
- Installer SHA-256: `dc4dce59c7a4dba8ec2ae25b9c59a64bb3199a2ceeda1ecca4fa2c5b5906d493`.
- Built at 2026-12-05T10:21:53Z.

Source: 28687bb7.

## 20261203-1323-81342e1

- Approvals by scope: the run mode is set Everywhere, per project or per session in Settings > Agents > Approvals; a locked Everywhere mode wins. A fifth mode, Approved up front, marks a project as agreed ahead of time (also from Home > Projects, right-click).
- Approve all on Home and in the Workshop decides every waiting card through the same Approve.
- Payments, deploys and sends to other people or the public always ask, however an agent spells them; Allowed never covers them. A program switched Off is refused before any Allowed rule. Allowed for a program (for example Revit) runs its commands without a card.
- Plan only stops effects only: pure nodes still solve and Run returns a result.
- BABOOM's panel lives in his own desktop window, standing bottom right outside ArchHub; the Studio no longer loads an in-page BABOOM panel.
- Home is the approved board of parametric blocks; Receipts are reachable from the tray; dialogs and Settings cards follow the design, with rows not built yet shown inert.
- The cloud sign-in token moved from settings.json into Windows Credential Manager.
- Startup: a busy update check or a stuck launcher no longer blocks the app opening.
- Published build 20261203-1323-81342e1 (source 81342e1).
- Installer SHA-256: `7b2d5f4b2b9c77905bf318bc4c36ac836ba889fbc1565a20ed42fe19a059813a`.
- Built at 2026-12-03T09:23:09Z.

Source: 81342e10.

## 20261130-2217-427baf0

- Published build 20261130-2217-427baf0 (source 427baf0).
- Installer SHA-256: `26b0e9791d5e55f2c5cae8761402f72f3a827c4bd48c3e8cff2af97893019f05`.
- Built at 2026-11-30T18:17:58Z.

Source: 427baf02.

## 20261127-0014-0377f10

- Published build 20261127-0014-0377f10 (source 0377f10).
- Installer SHA-256: `7a35f6c9c79f8fc78346b2d4b49f4dc9893bac8d0991f206e91d0c237be3a545`.
- Built at 2026-11-26T20:14:07Z.

Source: 0377f10d.

## 20261126-1106-4c008b6

- Published build 20261126-1106-4c008b6 (source 4c008b6).
- Installer SHA-256: `b123d572c833fa337449378c29a28f6dbe8e72bc7cd062c81e1cb142353a83ae`.
- Built at 2026-11-26T07:06:28Z.

Source: 4c008b6c.

## 20261126-0751-75f10a3

- Published build 20261126-0751-75f10a3 (source 75f10a3).
- Installer SHA-256: `e01af40dc12b36eda57f9305e66f29a8d507d67c381cb8d31e09db81f525d9ce`.
- Built at 2026-11-26T03:51:57Z.

Source: 75f10a3c.

## 20261126-0535-e24eeb4

- Published build 20261126-0535-e24eeb4 (source e24eeb4).
- Installer SHA-256: `167fc2eb5f5f922c0130483eccf75d662d270260f357d32c8fc4058ce5d911f6`.
- Built at 2026-11-26T01:35:11Z.

Source: e24eeb42.

## 20261126-0316-b81aa19

- Published build 20261126-0316-b81aa19 (source b81aa19).
- Installer SHA-256: `9847b694e818a1176228466e550bb289f31b14ed4a6645ff4f17dab757c31cb0`.
- Built at 2026-11-25T23:16:53Z.

Source: b81aa198.

## 20261126-0047-d8a8281

- Published build 20261126-0047-d8a8281 (source d8a8281).
- Installer SHA-256: `ff88687d738fd642d88bde8b8a7abb1897e4679b7d481e3912ba62fc0c5d8a52`.
- Built at 2026-11-25T20:47:32Z.

Source: d8a82810.

## 20261125-1700-ec8471c

- Home removes the number badges over agent avatars. Checking for active agents now remembers which processes have ended.
- The router uses updated OpenRouter model IDs for free requests.
- A previously saved connection stays available on this PC if the account service is temporarily unavailable. An explicit removal from the account clears the local copy.
- This desktop build can receive Facebook Page Messenger and Instagram messages when those channels are enabled for your connected account.

Source: ec8471c3.

## 20261125-1227-0d3464c

- Home lets you permanently delete a saved task. You can cancel before the file is removed.
- Settings groups controls under Account, Projects, Agents, Connections and This PC, including workspace rules.
- The desktop keeps a verified sign-in through a brief connection failure. An explicit account refusal still locks the workspace.
- The Windows updater gives active connector calls a short window to finish and reports interrupted calls explicitly.
- WhatsApp Business supports inbox reads for linked numbers. Linking a number requires the Meta Embedded Signup configuration.

Source: 0d3464c7.

## 20261124-1422-7a222b2

- Home and History reuse task information from the same canvas. Reopening an unchanged list does less disk work.
- If a cache entry is incomplete, ArchHub reads the saved canvas so the task keeps its scope and place in the project.
- Verification scope: Windows checks compared task names, scope and parent links in Home and History. With 200 saved canvases, reopening unchanged lists in a fresh process required zero canvas-file reads. Full signed-in Settings checks require a dedicated QA account.

Source: 7a222b21.

## 20261124-1020-c94004e

- When an update is ready and you are away, ArchHub can install it in a short gap between agent requests.
- Reopening ArchHub from the tray during an update check keeps the window open while you work.
- Verification scope: Windows tests covered reopening the tray window, unsaved changes, a running canvas and short gaps between agent requests. Full signed-in Settings checks require a dedicated QA account.

Source: c94004ea.

## 20261124-0654-c0fa09d

- Update now tells you when an agent has unfinished requests and when to try again. Long lists of requests get a short message.
- Workshop keeps processing when an agent replies twice to an older message. The first reply remains the answer, and both replies stay readable.
- Verification scope: The older installed mailbox reproduced the duplicate-reply error. The corrected mailbox preserved both replies through two delivery passes. Full signed-in Settings checks require a dedicated QA account.

Source: c0fa09da.

## 20261124-0344-a4980b0

- Workshop now keeps the message ID when its delivery receipt or request profile is busy. The composer shows which agents are still waiting.
- Select several agents by name or use @everyone. Each selected agent can receive the message on its next turn. Agents joining later can still read the room.
- Verification scope: In an isolated Windows profile, twelve selected Cursor hook recipients each received one copy on their first check. An interrupted group send left zero partial messages. Signed-in Home and Settings layout verification remains open.

Source: a4980b0c.

## 20261124-0112-9864b61

- ArchHub checks that a newer installer is ready before reporting busy connectors. When the installed build is current, the Update button clears. A real update still waits for work in progress.
- Workshop sends keep their delivery receipt if another writer is busy. A message delivered to a native agent is counted once, and checking for waiting work releases the database for other agents.
- Settings lets you pick a named project or Canvas session for scoped preferences.
- Verification scope: The twelve protected Settings checks and the named project/session picker have not been exercised in a signed-in Windows installation. The picker passed 34 browser checks and seven scoped-preference checks.

Source: 9864b61e.

## 20261123-2137-0ea5038

- Published build 20261123-2137-0ea5038 (source 0ea5038).
- Installer SHA-256: `6fccc11e7af901fea71ccc5492344c7ace13ab687bbc70d256a32ce346e54ad6`.
- Built at 2026-11-23T17:37:19Z.

Source: 0ea50380.

## 20261123-1723-50d908c

- Published build 20261123-1723-50d908c (source 50d908c).
- Installer SHA-256: `4921253b90ed16566199ca339efe85e9286c1dc558658ed1ed20349bd3efe38e`.
- Built at 2026-11-23T13:23:26Z.

Source: 50d908cd.

## 20261120-190757-44799181046-1-9d03226d4b06f52bd4db9ce0f5854351e6ee6899

- Published build 20261120-190757-44799181046-1-9d03226d4b06f52bd4db9ce0f5854351e6ee6899 (source 9d03226).
- Installer SHA-256: `796135faadb2d5f432bf6951508d5c997f04e735371e2028bfe989c1d139d037`.
- Built at 2026-11-20T19:49:55Z.

Source: 9d03226d.

## 20261120-171340-44781111196-1-c954dfb249b68d68a2326c0ee8e0f8770eeee23f

- Published build 20261120-171340-44781111196-1-c954dfb249b68d68a2326c0ee8e0f8770eeee23f (source c954dfb).
- Installer SHA-256: `1aea32482b2f1366e9c80b77d37a0509eaf08d0db9b97a7ce31ab2e3bff7695a`.
- Built at 2026-11-20T17:53:37Z.

Source: c954dfb2.

## 20261119-1847-9d8e490

- Published build 20261119-1847-9d8e490 (source 9d8e490).
- Installer SHA-256: `09c69fba467b972947303543b9f61fd6d1deb9729563ed77c7d534ce2c09f992`.
- Built at 2026-11-19T14:47:28Z.

Source: 9d8e4901.

## 20261119-1750-7f77383

- Published build 20261119-1750-7f77383 (source 7f77383).
- Installer SHA-256: `5546e96b2cb7ceb6ea8ca055f52fca6946de768b6ec27450442098888e92927c`.
- Built at 2026-11-19T13:50:11Z.

Source: 7f773831.

## 20261119-1615-d96e208

- Published build 20261119-1615-d96e208 (source d96e208).
- Installer SHA-256: `c9dab91cc62bad6e1f1db374b7f0423b8848767f376bc360f0b0515ad4bfee50`.
- Built at 2026-11-19T12:15:55Z.

Source: d96e2086.

## 20261119-1347-80c15f3

- Published build 20261119-1347-80c15f3 (source 80c15f3).
- Installer SHA-256: `4a9c5d155eef5c969c53144ee6c2e8dda86a42368c7d59e2ea6f290fcac2c151`.
- Built at 2026-11-19T09:47:49Z.

Source: 80c15f3f.

## 20261119-0904-665c785

- Published build 20261119-0904-665c785 (source 665c785).
- Installer SHA-256: `576c09573d2925e15ee85aa3d9e859be0927f473cd30887532c3b1d80df3e7d6`.
- Built at 2026-11-19T05:04:54Z.

Source: 665c785f.

## 20261119-0814-460c6d4

- Published build 20261119-0814-460c6d4 (source 460c6d4).
- Installer SHA-256: `2e1eb7ce47b53fb40105cd6b1f92f71aa2fbb16ddf0097e3710d7797dcd5fa2f`.
- Built at 2026-11-19T04:14:18Z.

Source: 460c6d4e.

## 20261119-0528-1483329

- Published build 20261119-0528-1483329 (source 1483329).
- Installer SHA-256: `6b5a5e9b8bfb57d9fa2a3ff473a3cc5d1a3985c7866099688904bb077c2e464b`.
- Built at 2026-11-19T01:29:09Z.

Source: 14833295.

## 20261119-0455-406861a

- Published build 20261119-0455-406861a (source 406861a).
- Installer SHA-256: `3f14101a2952cdea2ae86324339978e40af9d236812122e46f42cc0e27056c3b`.
- Built at 2026-11-19T00:56:00Z.

Source: 406861a6.

## 20261119-0308-f6837e9

- Published build 20261119-0308-f6837e9 (source f6837e9).
- Installer SHA-256: `6294d7114351e4a39d8adc6dcdd404fbf5589bea0335b403f4fb4044a0696181`.
- Built at 2026-11-18T23:08:21Z.

Source: f6837e94.

## 20261119-0230-2b6f16e

- Published build 20261119-0230-2b6f16e (source 2b6f16e).
- Installer SHA-256: `a0266af6f5fb2e15746fb7c90c14440439baae404cef7f941f85974a88a36d31`.
- Built at 2026-11-18T22:30:28Z.

Source: 2b6f16e6.

## 20261119-0151-bccaab3

- Published build 20261119-0151-bccaab3 (source bccaab3).
- Installer SHA-256: `7f6cf118f89b8cadefdd0b8617931beb9b0f86aa9011c9e6300f659bb502b73a`.
- Built at 2026-11-18T21:51:25Z.

Source: bccaab3e.

## 20261119-0024-95ecb5e

- Published build 20261119-0024-95ecb5e (source 95ecb5e).
- Installer SHA-256: `6f5db4b97964a7b24b6dc195e03fec30e76ad644cd896b0146012cf7830f1313`.
- Built at 2026-11-18T20:25:01Z.

Source: 95ecb5e3.

## 20261118-2357-e7a9f34

- Published build 20261118-2357-e7a9f34 (source e7a9f34).
- Installer SHA-256: `f0d0ef4e2515a6aceae2ee3c2ef4b4b3ec2935869ea605817aa6f90ca45d5664`.
- Built at 2026-11-18T19:57:21Z.

Source: e7a9f34d.

## 20261118-2307-9050b16

- Published build 20261118-2307-9050b16 (source 9050b16).
- Installer SHA-256: `c59f9c806d7ef6a2a45b3eb99ef61989e2f18eb12db1fe395d08c0e2fe4f3805`.
- Built at 2026-11-18T19:08:14Z.

Source: 9050b167.

## 20261118-2109-72d094a

- Published build 20261118-2109-72d094a (source 72d094a).
- Installer SHA-256: `c5f5a201c0a35b0608d5767915635e2b4aa8b2dfc2e0c280bb245021de19fefa`.
- Built at 2026-11-18T17:20:17Z.

Source: 72d094a9.

## 20261118-1948-aefb9f2

- Published build 20261118-1948-aefb9f2 (source aefb9f2).
- Installer SHA-256: `7ac454ead2cb999fcccffc39023c69f5565b4127eeab88876e68d755ebc6cad2`.
- Built at 2026-11-18T15:49:29Z.

Source: aefb9f2b.

## 20261118-1857-14dd8a9

- Published build 20261118-1857-14dd8a9 (source 14dd8a9).
- Installer SHA-256: `2d99df5be9b5703a5d5abf81cf4aa7e7e75dc953aa508576ecebda15d6f0577f`.
- Built at 2026-11-18T14:57:52Z.

Source: 14dd8a94.

## 20261118-1808-18fc069

- Published build 20261118-1808-18fc069 (source 18fc069).
- Installer SHA-256: `d2bf78bcc09d53cb16b9b506a5fcf64cff33753fcae1d0ae5bc6d51840341adf`.
- Built at 2026-11-18T14:17:58Z.

Source: 18fc0692.

## 20261118-1419-d5e9fa6

- Published build 20261118-1419-d5e9fa6 (source d5e9fa6).
- Installer SHA-256: `2669242cb0c4e223091a20bfdfd664c49960b992165d225cbe881880d878cb86`.
- Built at 2026-11-18T10:19:18Z.

Source: d5e9fa6c.

## 20261117-2144-ac0151d

- Published build 20261117-2144-ac0151d (source ac0151d).
- Installer SHA-256: `79d3de7a3949c183a06476f39b1977637d2bd613d85299b1685e03cdc01c2eba`.
- Built at 2026-11-17T17:44:49Z.

Source: ac0151d5.

## 20261117-2008-e924eb9

- Published build 20261117-2008-e924eb9 (source e924eb9).
- Installer SHA-256: `633f22c7533eb7c26c22a92bd0c1c77d630a2db4d47aa15d746ce9a2c585bd77`.
- Built at 2026-11-17T16:08:12Z.

Source: e924eb9a.

## 20261117-1821-e76d4e4

- Published build 20261117-1821-e76d4e4 (source e76d4e4).
- Installer SHA-256: `3f9af4ef4d1b025f79e14272645f32d61b427d82de9cba97f6dcec538ff02285`.
- Built at 2026-11-17T14:22:00Z.

Source: e76d4e4b.

## 20261117-1704-757dd10

- Published build 20261117-1704-757dd10 (source 757dd10).
- Installer SHA-256: `2ef78d17c36c952ec7b8cca09ff72c740ac82b1f63bda31c258541955c442a00`.
- Built at 2026-11-17T13:04:15Z.

Source: 757dd10a.

## 20261117-1405-40c16f7

- Published build 20261117-1405-40c16f7 (source 40c16f7).
- Installer SHA-256: `398b026c14287253ad86c38ad144250ba07e6b65f9ecac271865349a1a811234`.
- Built at 2026-11-17T10:05:41Z.

Source: 40c16f74.

## 20261117-1332-3a27df6

- Published build 20261117-1332-3a27df6 (source 3a27df6).
- Installer SHA-256: `188c34b5ac1b7b39868a61aaba16af231068b487cf9f49719bb21535f60f485f`.
- Built at 2026-11-17T09:32:45Z.

Source: 3a27df6e.

## 20261117-1046-38863dd

- Published build 20261117-1046-38863dd (source 38863dd).
- Installer SHA-256: `0166a2503688806135bc23a77ebbe6a02f2a1466555277d3feb6da429a51568b`.
- Built at 2026-11-17T06:46:39Z.

Source: 38863ddb.

## 20261117-0930-36a420b

- Published build 20261117-0930-36a420b (source 36a420b).
- Installer SHA-256: `36761351aba991c53583dd67d0f256ab2fb3b0b96614512b9f2e4655c5b12267`.
- Built at 2026-11-17T05:30:56Z.

Source: 36a420b6.

## 20261117-0751-c5bd075

- Published build 20261117-0751-c5bd075 (source c5bd075).
- Installer SHA-256: `9a650187283ba58bdb9e28736bfb21e0bb64c8e514ac362a11f3853d1282630a`.
- Built at 2026-11-17T03:51:12Z.

Source: c5bd075e.

## 20261117-0641-6fd78bb

- Published build 20261117-0641-6fd78bb (source 6fd78bb).
- Installer SHA-256: `a36847d03f347db966ac9ebea407f529705e6331869d5de25758c1e323e9acc0`.
- Built at 2026-11-17T02:41:53Z.

Source: 6fd78bb6.

## 20261117-0527-4e99e2d

- Published build 20261117-0527-4e99e2d (source 4e99e2d).
- Installer SHA-256: `5e43e7bc6206910f266ad29a2773623cd3c1473d817a2e5c9b9bab9a676147e3`.
- Built at 2026-11-17T01:28:02Z.

Source: 4e99e2df.

## 20261117-0440-39c2b89

- Published build 20261117-0440-39c2b89 (source 39c2b89).
- Installer SHA-256: `6064e2cf8b9545607d61a939a6713c2a1257b8d7219740132f23572ea7f81c01`.
- Built at 2026-11-17T00:40:05Z.

Source: 39c2b897.

## 20261117-0357-c2e209e

- Published build 20261117-0357-c2e209e (source c2e209e).
- Installer SHA-256: `42f0228f160804b60429e680a562fa1a6bd3635b4a3d90b2c3367703c2b069c8`.
- Built at 2026-11-16T23:57:13Z.

Source: c2e209e9.

## 20261117-0307-7ba74b8

- Published build 20261117-0307-7ba74b8 (source 7ba74b8).
- Installer SHA-256: `22268e82a83a6b180dab6e19202d51d8b5bd1a6471f90cf810ad4986aa75060b`.
- Built at 2026-11-16T23:07:27Z.

Source: 7ba74b8b.

## 20261117-0225-d1c2f7c

- Published build 20261117-0225-d1c2f7c (source d1c2f7c).
- Installer SHA-256: `5f0343e96e21c94ec43212a1ee69117b119507fbaaf6e5917750b0c261f07775`.
- Built at 2026-11-16T22:25:18Z.

Source: d1c2f7ce.

## 20261117-0037-eacc71e

- Published build 20261117-0037-eacc71e (source eacc71e).
- Installer SHA-256: `a31a1832874a3c2580bc61c41cb3b2b0821cf17585111edeece0ddf3f606e392`.
- Built at 2026-11-16T20:37:20Z.

Source: eacc71eb.

## 20261116-2347-146ae14

- Published build 20261116-2347-146ae14 (source 146ae14).
- Installer SHA-256: `f52fcd36057b7e43401e4d089da8faf23c5d983068b97adcb0a97aaa31ea84bb`.
- Built at 2026-11-16T19:47:39Z.

Source: 146ae140.

## 20261116-1910-aac93f6

- Published build 20261116-1910-aac93f6 (source aac93f6).
- Installer SHA-256: `ff92d7dc4133c9f19def369100d1dc2af2776de3215815a8e65b812737aa681f`.
- Built at 2026-11-16T15:10:26Z.

Source: aac93f65.

## 20261113-0022-60dc0f8

- A session is one piece of work. An agent that starts in a project joins the open piece of work there; a request always goes to the session of that same project and request. An interruption does not end it: the next agent continues on the same file and thread, with a short handover note.
- Home shows one row per piece of work, with the agents on it as avatars.
- Settings follows the approved board: no composer or companion over the page, one-line value boxes, a description under each label, real account state, and no rows or sections that do nothing.
- Outlook reply drafts carry one greeting and one closing.
- Known gaps: On a new computer the "agent started" signal is not set up by the installer yet; OpenCode and Goose do not send it.; Canvas step previews, the Library tree and project grouping are still to come.

Source: 60dc0f8e.

## 20261112-1644-514b937

- Published build 20261112-1644-514b937 (source 514b937).
- Installer SHA-256: `3bb8b8ceb29ed5ac64fc59486de5610eb023299e09f5fff8924770fa64e84cf6`.
- Built at 2026-11-12T12:44:59Z.

Source: 514b9379.

## 20261112-1419-b976a45

- Published build 20261112-1419-b976a45 (source b976a45).
- Installer SHA-256: `5eebdc55cb77d881701e8c5960feb17acc87a26cfef88afec4151a75aeca011c`.
- Built at 2026-11-12T10:19:55Z.

Source: b976a451.

## 20261112-0647-43c6e9b

- Published build 20261112-0647-43c6e9b (source 43c6e9b).
- Installer SHA-256: `9915b6fe84760ab819fb4af7194d0365b92604a55ffd6f4fe59020064f6ff667`.
- Built at 2026-11-12T02:47:45Z.

Source: 43c6e9be.

## 20261112-0420-1c973f7

- Published build 20261112-0420-1c973f7 (source 1c973f7).
- Installer SHA-256: `fb64146fdfc8965e5119f2975b30a5acca18470eea7b6a42829595f73e28d120`.
- Built at 2026-11-12T00:20:48Z.

Source: 1c973f7f.

## 20261111-1409-f6dc2d1

- Published build 20261111-1409-f6dc2d1 (source f6dc2d1).
- Installer SHA-256: `96434e6c618c122852a73fd29bf9635377c757ceafdbfb27dda2b12e664a18ef`.
- Built at 2026-11-11T10:09:40Z.

Source: f6dc2d1d.

## 20261108-2023-c4577fe

- Published build 20261108-2023-c4577fe (source c4577fe).
- Installer SHA-256: `eadfa7cc313965666d0408740fa3d8be8dbd8813755dee64ee8f01b999f3d475`.
- Built at 2026-11-08T16:23:50Z.

Source: c4577fe6.

## 20261108-1823-cec85db

- Published build 20261108-1823-cec85db (source cec85db).
- Installer SHA-256: `ed70f16ac97215419d4a61452e9d1bd27bae28e57579c9a201689a042af99112`.
- Built at 2026-11-08T14:23:17Z.

Source: cec85db5.

## 20261108-1606-da12106

- Published build 20261108-1606-da12106 (source da12106).
- Installer SHA-256: `871ccd26a1d10edcfdc7155e3554177d8a4e7385b6c8dfb885ba0f8e6c63a67e`.
- Built at 2026-11-08T12:06:12Z.

Source: da12106d.

## 20261108-1439-5485e44

- Published build 20261108-1439-5485e44 (source 5485e44).
- Installer SHA-256: `648bda9a3600da7e80422fdd992d132f313bb4c18538a1d500481c0c2bc92a14`.
- Built at 2026-11-08T10:39:50Z.

Source: 5485e440.

## 20261108-0510-094452b

- Published build 20261108-0510-094452b (source 094452b).
- Installer SHA-256: `d16d5848d842f4e746e7fd002bb3329cd233d40637db26be993d424141d049f3`.
- Built at 2026-11-08T01:11:19Z.

Source: 094452b9.

## 20261108-0356-ed79824

- Published build 20261108-0356-ed79824 (source ed79824).
- Installer SHA-256: `e4175c44d747181b1f3bb006e42e6d82fece11aed110d6afeedc8d232435b1ef`.
- Built at 2026-11-07T23:56:39Z.

Source: ed79824e.

## 20261108-0143-37d007e

- Published build 20261108-0143-37d007e (source 37d007e).
- Installer SHA-256: `07559cce15a205e9b69368b4fd1f5997815d4d3f2e108f534adce15df308ba74`.
- Built at 2026-11-07T21:43:07Z.

Source: 37d007ee.

## 20261107-2320-37990c4

- Published build 20261107-2320-37990c4 (source 37990c4).
- Installer SHA-256: `0227af88660c80fabec616b635eb9fb1f663ff7a2f7197d69e064a9976ae4d93`.
- Built at 2026-11-07T19:20:40Z.

Source: 37990c42.

## 20261107-2130-aef09cd

- Published build 20261107-2130-aef09cd (source aef09cd).
- Installer SHA-256: `9ccf4e6ac1380d3190612667c1953523e67915d67c821f3ed77aab342d8ec402`.
- Built at 2026-11-07T17:30:16Z.

Source: aef09cd1.

## 20261107-1051-7b88a09

- Published build 20261107-1051-7b88a09 (source 7b88a09).
- Installer SHA-256: `7baa0bf8e22e43ea38b890886896975d18b288e323fe18e84f9e98d359a573e3`.
- Built at 2026-11-07T06:52:26Z.

Source: 7b88a099.

## 20261107-0711-26d89e3

- Published build 20261107-0711-26d89e3 (source 26d89e3).
- Installer SHA-256: `c5cb807fad70333cb33e5e6cded0280c78f5924f8bd4a2acec54024d0f1419f1`.
- Built at 2026-11-07T03:11:44Z.

Source: 26d89e33.

## 20261107-0448-836010a

- Published build 20261107-0448-836010a (source 836010a).
- Installer SHA-256: `c450ff71c519b9ea88941d50b1804b3e3af00316a1b23a030c9bfb9e6b56783a`.
- Built at 2026-11-07T00:48:10Z.

Source: 836010a5.

## 20261107-0255-e7a221a

- Published build 20261107-0255-e7a221a (source e7a221a).
- Installer SHA-256: `639f117c5b0ece3288f7345b1d13ec2ea4c5d691fed1a2573d3c1fe0ce934c29`.
- Built at 2026-11-06T22:55:57Z.

Source: e7a221a4.

## 20261106-1807-4302876

- Published build 20261106-1807-4302876 (source 4302876).
- Installer SHA-256: `02d3351eaa0d8a0d3d90efea66ac21a030ab0ca5cf05ab3c7b63feac2480e10f`.
- Built at 2026-11-06T14:07:13Z.

Source: 43028761.

## 20261106-1623-55bfba2

- Published build 20261106-1623-55bfba2 (source 55bfba2).
- Installer SHA-256: `d2b943852ba1f6a6d7ad7e1d8b4df0c5e961e0bafa4c62acc67ab6e409ea166a`.
- Built at 2026-11-06T12:23:47Z.

Source: 55bfba2d.

## 20261106-1250-3bc99f5

- Published build 20261106-1250-3bc99f5 (source 3bc99f5).
- Installer SHA-256: `36c3747dcea31b5c62de9afd3ed017cc0663aa75972eb7029c6f02aab493f860`.
- Built at 2026-11-06T08:51:02Z.

Source: 3bc99f59.

## 20261106-0418-98f72c9

- Published build 20261106-0418-98f72c9 (source 98f72c9).
- Installer SHA-256: `e219444b62369c4eecc56e27c09b3ec429babaf6dd316131ca7f458ac8125188`.
- Built at 2026-11-06T00:18:10Z.

Source: 98f72c9e.

## 20261106-0238-8ca4323

- Published build 20261106-0238-8ca4323 (source 8ca4323).
- Installer SHA-256: `975b52ad095dfb6f7b71a07c9d2530410b15957e5bd53bf378dc1fad41223f2d`.
- Built at 2026-11-05T22:38:48Z.

Source: 8ca4323e.

## 20261106-0010-f222fc3

- Published build 20261106-0010-f222fc3 (source f222fc3).
- Installer SHA-256: `affcd2f53593b6d281a7fb1474f35c06b0649f33286e0dffe7173965cfb8009f`.
- Built at 2026-11-05T20:10:26Z.

Source: f222fc38.

## 20261105-1429-7819bb9

- Published build 20261105-1429-7819bb9 (source 7819bb9).
- Installer SHA-256: `e11bac2297cb1f08ceb058c6cf699b422abe980f2d8188977807208c740f1bd1`.
- Built at 2026-11-05T10:29:57Z.

Source: 7819bb97.

## 20261104-1059-b9c88da

- Published build 20261104-1059-b9c88da (source b9c88da).
- Installer SHA-256: `2212dca282e109f290c7e6e468314aea2e8555e74e34b5fb0ec5ca7626248ce3`.
- Built at 2026-11-04T07:00:02Z.

Source: b9c88dae.

## 20261104-0959-05540ff

- Published build 20261104-0959-05540ff (source 05540ff).
- Installer SHA-256: `096aa17e320ea8b851acd16d521e6078c59e4bba3c6d30f70ba4a9ffccde6251`.
- Built at 2026-11-04T05:59:12Z.

Source: 05540ff8.

## 20261103-1052-a108ce3

- Published build 20261103-1052-a108ce3 (source a108ce3).
- Installer SHA-256: `1375e236455690d45d397cd45597798f415ca32409e5a52f064ae8278148d2aa`.
- Built at 2026-11-03T06:52:30Z.

Source: a108ce3d.

## 20261103-0356-1eb1e9d

- Published build 20261103-0356-1eb1e9d (source 1eb1e9d).
- Installer SHA-256: `d044a6192a554373ca99c8272873401f3ed13a4e6dd338473f46680f256be519`.
- Built at 2026-11-02T23:56:34Z.

Source: 1eb1e9dc.

## 20261102-2056-bec8cea

- Published build 20261102-2056-bec8cea (source bec8cea).
- Installer SHA-256: `713c0b0edf81792b8fb60907ccef08358ffdd141b7941656471752fda12f2d40`.
- Built at 2026-11-02T16:56:56Z.

Source: bec8ceac.

## 20261102-1938-ae17045

- Published build 20261102-1938-ae17045 (source ae17045).
- Installer SHA-256: `500d01c2355f20a120dcbafe18d99c89e8c33b8c1436faf9a47c218a4d312a60`.
- Built at 2026-11-02T15:38:18Z.

Source: ae17045f.

## 20261102-1510-6fa6e92

- Published build 20261102-1510-6fa6e92 (source 6fa6e92).
- Installer SHA-256: `3d9f8be5e2d446ad2db9784704636f66fdcf3f9d5963de67d780a13c58a6ac00`.
- Built at 2026-11-02T11:10:37Z.

Source: 6fa6e920.

## 20261102-1148-0874162

- Published build 20261102-1148-0874162 (source 0874162).
- Installer SHA-256: `937702657af20056fe7ed3da98319ca46dc58f70ba8025de2ddcc5706145e5d6`.
- Built at 2026-11-02T07:48:07Z.

Source: 0874162d.

## 20261102-0311-9a9ed41

- Published build 20261102-0311-9a9ed41 (source 9a9ed41).
- Installer SHA-256: `d09ff246d0123c8a29a3153d0eaaa7d516dbd504d363820ad52d28228bfa5109`.
- Built at 2026-11-01T23:11:19Z.

Source: 9a9ed414.

## 20261101-2325-f557cb3

- Published build 20261101-2325-f557cb3 (source f557cb3).
- Installer SHA-256: `9623cc1ed387605425a498aeb554123d71a18d1bf9c4fad6a412478fa1d299b3`.
- Built at 2026-11-01T19:25:55Z.

Source: f557cb3c.

## 20261101-1919-86aa03a

- Published build 20261101-1919-86aa03a (source 86aa03a).
- Installer SHA-256: `81d1e48c686786f86769ad22d402c02263a8f0a36e6b766e416dd83f385d90e1`.
- Built at 2026-11-01T15:19:26Z.

Source: 86aa03a7.

## 20261101-1632-33c0a1e

- Published build 20261101-1632-33c0a1e (source 33c0a1e).
- Installer SHA-256: `47762d0ea16221d332e8c2e321d5f195455c977d3b17e3a1b266bfe24140abb0`.
- Built at 2026-11-01T12:32:08Z.

Source: 33c0a1e2.

## 20261101-1446-f0bd1c6

- Published build 20261101-1446-f0bd1c6 (source f0bd1c6).
- Installer SHA-256: `bbfd86d5ff4a04ea24bae5a9268279c685291817aed60b94a4f82317057a01c2`.
- Built at 2026-11-01T10:46:22Z.

Source: f0bd1c67.

## 20261101-1203-9b01b8a

- Published build 20261101-1203-9b01b8a (source 9b01b8a).
- Installer SHA-256: `2cefb6028350057d87b32d59f856dfa20bb43ee0276bf5bf3d9504ad000b1d53`.
- Built at 2026-11-01T08:03:35Z.

Source: 9b01b8a4.

## 20261101-0623-7811f5a

- Published build 20261101-0623-7811f5a (source 7811f5a).
- Installer SHA-256: `1f48267cb44d1456ebd91d9c3ae1fbc1ea523e4891a9611585ef941fe07dbc8a`.
- Built at 2026-11-01T02:23:46Z.

Source: 7811f5ac.

## 20261101-0258-7011acd

- Published build 20261101-0258-7011acd (source 7011acd).
- Installer SHA-256: `b23d7d14772a2ef3e3f677fac4a301013d0897f1adf35b9d47bd46ad5e497918`.
- Built at 2026-10-31T22:58:09Z.

Source: 7011acd3.

## 20261101-0109-68c8941

- Published build 20261101-0109-68c8941 (source 68c8941).
- Installer SHA-256: `8bc4c5efeb4ef9358d0ad4a0bc870aac16876f385acd89b2139f65e162427131`.
- Built at 2026-10-31T21:09:27Z.

Source: 68c8941b.

## 20261031-2348-360dee7

- Published build 20261031-2348-360dee7 (source 360dee7).
- Installer SHA-256: `9a5b805cade28e1d3a2b3c5a4c8303fbaa2edde5eb12883a123083434a97483d`.
- Built at 2026-10-31T19:48:08Z.

Source: 360dee76.

## 20261031-2239-6e191c3

- Published build 20261031-2239-6e191c3 (source 6e191c3).
- Installer SHA-256: `d940c33a063ca41d0348b994b4eb5d15e32ebdb1ba94357350e4e9a4f492c0d3`.
- Built at 2026-10-31T18:39:07Z.

Source: 6e191c38.

## 20261031-2047-c2ed2fa

- Published build 20261031-2047-c2ed2fa (source c2ed2fa).
- Installer SHA-256: `360d81cd5c0f6626013449b97ece6a8a085d45d0d033994bc026feae3db57ace`.
- Built at 2026-10-31T16:47:25Z.

Source: c2ed2fa8.

## 20261031-1907-44cb112

- Published build 20261031-1907-44cb112 (source 44cb112).
- Installer SHA-256: `1d557834c832c857772073649637e0ad4c189a8e175caf1889e99b5bf1a38801`.
- Built at 2026-10-31T15:07:12Z.

Source: 44cb112e.

## 20261031-1754-412f98e

- Published build 20261031-1754-412f98e (source 412f98e).
- Installer SHA-256: `4ce27cac27083e679e824e081a4f2c8d64911ac7eadea14d9a77627ce829faa2`.
- Built at 2026-10-31T13:54:57Z.

Source: 412f98e7.

## 20261031-1413-f33e783

- Published build 20261031-1413-f33e783 (source f33e783).
- Installer SHA-256: `5546a6bbd2de0fa975fa9e0b831024e3e9845c66a6a525114f063ac9cd6d13f2`.
- Built at 2026-10-31T10:13:20Z.

Source: f33e783b.

## 20261030-1724-801242d

- Published build 20261030-1724-801242d (source 801242d).
- Installer SHA-256: `79a781f6fcc376383e06958829e0a7c8509a40f1acdd930c37324eb75abc24bf`.
- Built at 2026-10-30T13:24:16Z.

Source: 801242d2.

## 20261030-1702-e921c29

- Published build 20261030-1702-e921c29 (source e921c29).
- Installer SHA-256: `424036444e21a845db4ca134e4322bf22e67784863a7159a3de79144beb99cd5`.
- Built at 2026-10-30T13:02:40Z.

Source: e921c29d.

## 20261030-1627-3ddc651

- Published build 20261030-1627-3ddc651 (source 3ddc651).
- Installer SHA-256: `38d5ba12c0fe3ab0bfdd17d38939d4c16e2dc16eaa726c130508a5089c7a53af`.
- Built at 2026-10-30T12:27:36Z.

Source: 3ddc651e.

## 20261030-1355-c2491a0

- Published build 20261030-1355-c2491a0 (source c2491a0).
- Installer SHA-256: `ec9cd3d1321e3f2cc7ad9e6b612805bbab73add8ae56a49324f9220fa5320556`.
- Built at 2026-10-30T09:55:28Z.

Source: c2491a00.

## 20261030-1316-9d1a971

- Published build 20261030-1316-9d1a971 (source 9d1a971).
- Installer SHA-256: `ec424c828d2a9a05a8e0b2c665b39a34f4ce830fa25f220dc631b919ed7a3096`.
- Built at 2026-10-30T09:16:33Z.

Source: 9d1a9719.

## 20261030-1200-5520a6f

- Published build 20261030-1200-5520a6f (source 5520a6f).
- Installer SHA-256: `ebc6313b669671dc5fcbc9bfcb613863cb1834c0228227ff2e0ce5bcc4736111`.
- Built at 2026-10-30T08:00:56Z.

Source: 5520a6fa.

## 20261029-1822-026c260

- Published build 20261029-1822-026c260 (source 026c260).
- Installer SHA-256: `f9222b7551a60045890da526cc5015cd625382229db7cdc45096d09d483d34d5`.
- Built at 2026-10-29T14:22:09Z.

Source: 026c2607.

## 20261029-1358-37f626c

- Published build 20261029-1358-37f626c (source 37f626c).
- Installer SHA-256: `ff6fb46c77aa951e4a77f12a6876ca16bfa377cba277588f20a160160209dc53`.
- Built at 2026-10-29T09:58:27Z.

Source: 37f626c5.

## 20261027-0744-8b19425

- Published build 20261027-0744-8b19425 (source 8b19425).
- Installer SHA-256: `c1afa6b00307a34a6aec7b9972dfeca37215c75c59d750ef9b6770c59c894a78`.
- Built at 2026-10-27T03:44:31Z.

Source: 8b19425a.

## 20261027-0557-b5e0ce4

- Published build 20261027-0557-b5e0ce4 (source b5e0ce4).
- Installer SHA-256: `ec5a94073756dba0df2a49c051a99084c2748fcda07a3d866968784e82cdc6ae`.
- Built at 2026-10-27T01:57:31Z.

Source: b5e0ce4c.

## 20261027-0428-90fc45e

- Published build 20261027-0428-90fc45e (source 90fc45e).
- Installer SHA-256: `a507a9877f394919b0a3ee796357e8463eecf546a663bb68ab66945aae5a8289`.
- Built at 2026-10-27T00:28:08Z.

Source: 90fc45ed.

## 20261027-0232-f00b3cf

- Published build 20261027-0232-f00b3cf (source f00b3cf).
- Installer SHA-256: `11e9944a72363abd8f6ee7a68003f2232839e8ac5cf7ec04c1b7ac98ee0cf651`.
- Built at 2026-10-26T22:32:59Z.

Source: f00b3cf0.

## 20261027-0032-fbb6b7c

- Published build 20261027-0032-fbb6b7c (source fbb6b7c).
- Installer SHA-256: `cc699691f9964854dcee13f3b3b6f085b4eb04da6a35c47ed6d73548cbba39ff`.
- Built at 2026-10-26T20:32:34Z.

Source: fbb6b7c7.

## 20261026-2125-2a6d8b4

- Published build 20261026-2125-2a6d8b4 (source 2a6d8b4).
- Installer SHA-256: `696ca299d1d4e918d90033d1c3717a6427aabd37ba45f2fb317545d2c1b48c51`.
- Built at 2026-10-26T17:25:49Z.

Source: 2a6d8b4c.

## 20261026-0631-294a116

- Published build 20261026-0631-294a116 (source 294a116).
- Installer SHA-256: `b2354e534be748671f69855cab85f5e24ec1a37f1e897ff3a918aede2ffa0c03`.
- Built at 2026-10-26T02:31:58Z.

Source: 294a1168.

## 20261026-0336-6b76b50

- Published build 20261026-0336-6b76b50 (source 6b76b50).
- Installer SHA-256: `1e5a15821296b88a65d7ab275675e3399711951da3f49121b81df17944bdee82`.
- Built at 2026-10-25T23:36:55Z.

Source: 6b76b50c.

## 20261025-2346-5389bfe

- Published build 20261025-2346-5389bfe (source 5389bfe).
- Installer SHA-256: `606f360177aa4d45bc046fe2bbc78d72272fedd888c5d3787f372c9781448043`.
- Built at 2026-10-25T19:46:21Z.

Source: 5389bfe1.

## 20261025-1812-0a1306f

- Published build 20261025-1812-0a1306f (source 0a1306f).
- Installer SHA-256: `620d85bda82907e3470bda4e55d34e2ee685921f407cadb16d59e346ba01d59a`.
- Built at 2026-10-25T14:12:58Z.

Source: 0a1306f2.

## 20261025-1524-52097a9

- Published build 20261025-1524-52097a9 (source 52097a9).
- Installer SHA-256: `bb91590dabc8586d79da83dcf4bd9994c2d763263d91529a923f4591e3b5ee8b`.
- Built at 2026-10-25T11:24:29Z.

Source: 52097a9f.

## 20261025-1045-93ad3da

- Published build 20261025-1045-93ad3da (source 93ad3da).
- Installer SHA-256: `2f2626fc5ff76ea498cff0c89d23eea1737bf6486f92f9bca65e0b95816d20c8`.
- Built at 2026-10-25T06:45:25Z.

Source: 93ad3da3.

## 20261025-0812-a47ac35

- Published build 20261025-0812-a47ac35 (source a47ac35).
- Installer SHA-256: `e0ee81a7ba3755fcc52fd499c3f61aa5f969493c04637751bd37f50e984c67b5`.
- Built at 2026-10-25T04:12:38Z.

Source: a47ac351.

## 20261025-0517-f1cd9a0

- Published build 20261025-0517-f1cd9a0 (source f1cd9a0).
- Installer SHA-256: `831df03c786a5acba74fca2169a24be809abd71c771582d00940640e87e57b37`.
- Built at 2026-10-25T01:17:59Z.

Source: f1cd9a04.

## 20261025-0303-7a8f520

- Published build 20261025-0303-7a8f520 (source 7a8f520).
- Installer SHA-256: `538e9658ae99e5b8d9a346062e51bc36d150564f7e15db687b08ecea80f068fa`.
- Built at 2026-10-24T23:03:28Z.

Source: 7a8f5209.

## 20261025-0031-8750ff6

- Published build 20261025-0031-8750ff6 (source 8750ff6).
- Installer SHA-256: `8ecc4113f0b1c2242ac736a7583fcb01246094182b46f80168198d14801ce382`.
- Built at 2026-10-24T20:31:38Z.

Source: 8750ff65.

## 20261024-2125-fc083e1

- Published build 20261024-2125-fc083e1 (source fc083e1).
- Installer SHA-256: `5d6bcdd9739f2600303e554b9ccaac92c64ca49e7534f71cb8be65066780e2d0`.
- Built at 2026-10-24T17:25:05Z.

Source: fc083e13.

## 20261024-1643-1840033

- Published build 20261024-1643-1840033 (source 1840033).
- Installer SHA-256: `3b62b565a62b7fd9cf9d1cd40650c3a7fab6116e1408f907a7dc247c408a9d45`.
- Built at 2026-10-24T12:43:01Z.

Source: 18400331.

## 20261023-1543-1036fcc

- Published build 20261023-1543-1036fcc (source 1036fcc).
- Installer SHA-256: `21e9604d95600abc4d646e051fe5fd6733a5da382edfaa0357c0cfdcb95bf856`.
- Built at 2026-10-23T11:43:48Z.

Source: 1036fcc5.

## 20261023-1159-4feea6b

- Published build 20261023-1159-4feea6b (source 4feea6b).
- Installer SHA-256: `5ae8ba6b68c37beac84411fad15a28a226fa7dfe9e68569301ffcd3ce0776227`.
- Built at 2026-10-23T07:59:42Z.

Source: 4feea6b3.

## 20261023-0743-90624b7

- Published build 20261023-0743-90624b7 (source 90624b7).
- Installer SHA-256: `5cd823f0f60b7a02c7f87508e97de089c229f850d3c5214f30905dce72647ec2`.
- Built at 2026-10-23T03:43:29Z.

Source: 90624b71.

## 20261023-0602-66b2344

- Published build 20261023-0602-66b2344 (source 66b2344).
- Installer SHA-256: `34496f51929a31aab8c8630c42278fb445b333cb67c06f822cdd7e45887ca33e`.
- Built at 2026-10-23T02:02:47Z.

Source: 66b23441.

## 20261023-0500-318cc46

- Published build 20261023-0500-318cc46 (source 318cc46).
- Installer SHA-256: `13f821f4e989e6704c70efefd38cb54eb396fd8bdc7fd107fa38eb932de38933`.
- Built at 2026-10-23T01:00:14Z.

Source: 318cc467.

## 20261023-0423-318cc46

- Published build 20261023-0423-318cc46 (source 318cc46).
- Installer SHA-256: `dda4d592d0e155ff56b095250e311129a366507b19e8bcc493f6531e5df3b29a`.
- Built at 2026-10-23T00:23:18Z.

Source: 318cc467.

## 20261023-0221-8e96233

- Published build 20261023-0221-8e96233 (source 8e96233).
- Installer SHA-256: `966ac4d0f946e05ee45d8790f2071041820ffe7ce5304d6263a572d0f97f6478`.
- Built at 2026-10-22T22:21:48Z.

Source: 8e962338.

## 20261022-2223-3891760

- Published build 20261022-2223-3891760 (source 3891760).
- Installer SHA-256: `211fa502d6cdfd62548037b099e7c0761d4a3b3f82bed73d9bee9eeec32fd378`.
- Built at 2026-10-22T18:23:46Z.

Source: 38917603.

## 20261022-1726-de83244

- Published build 20261022-1726-de83244 (source de83244).
- Installer SHA-256: `c103a00d06cb91e03ddb9fa5280a77828d236bd40e9448d58383c733da25cb72`.
- Built at 2026-10-22T13:26:03Z.

Source: de832441.

## 20261022-1528-d5f230c

- Published build 20261022-1528-d5f230c (source d5f230c).
- Installer SHA-256: `34eb052ba5e44bf0a0b2e8466746e1187a67000f709010d1b94df61e6b493ee2`.
- Built at 2026-10-22T11:28:19Z.

Source: d5f230c9.

## 20261022-1411-572df3c

- Published build 20261022-1411-572df3c (source 572df3c).
- Installer SHA-256: `d666858e2632421514f8f8f3996439063bfb4d1da7b25775f1122879d6f849cb`.
- Built at 2026-10-22T10:11:26Z.

Source: 572df3cd.

## 20261022-1214-689d4d7

- Published build 20261022-1214-689d4d7 (source 689d4d7).
- Installer SHA-256: `4f15f967a7daac084d10a12fcc44625f92813beea3830905c76c7aff8af89682`.
- Built at 2026-10-22T08:14:51Z.

Source: 689d4d78.

## 20261022-1145-7a38a21

- Published build 20261022-1145-7a38a21 (source 7a38a21).
- Installer SHA-256: `cd1076fe5dbd1eda9680b58ed408862e4293470206e63d13d560300601273bef`.
- Built at 2026-10-22T07:45:52Z.

Source: 7a38a215.

## 20261022-0735-13a6ee8

- Published build 20261022-0735-13a6ee8 (source 13a6ee8).
- Installer SHA-256: `c73646a9f21390584db0a72aadb75ef5ba08fdaab751a72fd9de557c06889293`.
- Built at 2026-10-22T03:36:38Z.

Source: 13a6ee81.

## 20261022-0310-faf9ccf

- Published build 20261022-0310-faf9ccf (source faf9ccf).
- Installer SHA-256: `e5748ebb8c74e836ebf4c996ade4ef519a19389543522a1637aeb0a526233ed1`.
- Built at 2026-10-21T23:01:20Z.

Source: faf9ccf4.

## 20261021-1950-da8508d

- Published build 20261021-1950-da8508d (source da8508d).
- Installer SHA-256: `d805065228567fc114290f939055f6c5ec856eb477d7a7e10a61faf36e517a87`.
- Built at 2026-10-21T15:45:43Z.

Source: da8508d6.

## 20261021-1848-f7860e6

- Published build 20261021-1848-f7860e6 (source f7860e6).
- Installer SHA-256: `6eafdb2d550a15e0f0f8331a75dc024792bab0512230eae7d1f04781b0c77d86`.
- Built at 2026-10-21T14:49:25Z.

Source: f7860e63.

## 20261021-1550-3929140

- Published build 20261021-1550-3929140 (source 3929140).
- Installer SHA-256: `c9b1c0bf10f21461625b7c9d5ccc4c28292e39f0c0a8013caf71f78eb5ad3f9a`.
- Built at 2026-10-21T11:39:20Z.

Source: 39291405.

## 20261013-0307-2d0d9ae

- Published build 20261013-0307-2d0d9ae (source 2d0d9ae).
- Installer SHA-256: `d5a156147fb8f08c20c9b4b7e8d004db51d70721de07c604351b16d644c65989`.
- Built at 2026-10-12T23:07:05Z.

Source: 2d0d9aef.

## 20261013-0100-d72f413

- Published build 20261013-0100-d72f413 (source d72f413).
- Installer SHA-256: `74c6ddefb02a50be1bc6a17fdca523e07423ee5f6f81907636501c300dc67ba5`.
- Built at 2026-10-12T21:00:37Z.

Source: d72f4131.

## 20261012-2248-35d3a11

- Published build 20261012-2248-35d3a11 (source 35d3a11).
- Installer SHA-256: `796fbded2a35a35bb14051209e955631571f2026e25096e072cbfa397a4e3a27`.
- Built at 2026-10-12T18:48:42Z.

Source: 35d3a113.

## 20261012-2111-38784e5

- Published build 20261012-2111-38784e5 (source 38784e5).
- Installer SHA-256: `5b9519d716e9b02509602741b6de3bb41573839dbabbf9e9a9a13d3846161a24`.
- Built at 2026-10-12T17:12:25Z.

Source: 38784e50.

## 20261012-1834-d6fcc6c

- Published build 20261012-1834-d6fcc6c (source d6fcc6c).
- Installer SHA-256: `1f1c90ee576fa62d3e42c8a2846b49ba17d3e039b6c9b2c6f8b25af61ce51b36`.
- Built at 2026-10-12T14:35:01Z.

Source: d6fcc6ca.

## 20261012-1647-ec19607

- Published build 20261012-1647-ec19607 (source ec19607).
- Installer SHA-256: `37a531407f3cc97d4cd3d1b65b45347ef105b49729c80680eed19a91c2073c23`.
- Built at 2026-10-12T12:47:33Z.

Source: ec196077.

## 20261012-0304-2cc408f

- Published build 20261012-0304-2cc408f (source 2cc408f).
- Installer SHA-256: `496a4b1c87f786fbd15a7f847c754d8ef16ab0359402d40d347d69ecd7cb0318`.
- Built at 2026-10-11T23:05:08Z.

Source: 2cc408f6.

## 20261011-2310-dfb054e

- Published build 20261011-2310-dfb054e (source dfb054e).
- Installer SHA-256: `89fcbb2fe94e10c20d16dc62a95f0bf65664d903ca48116a292a14874f0fb4a2`.
- Built at 2026-10-11T19:10:39Z.

Source: dfb054e5.

## 20261011-1717-0baa30b

- Published build 20261011-1717-0baa30b (source 0baa30b).
- Installer SHA-256: `0b4999f9db2dc555a9941bdc45dd4029edf57a1a692f5950540729d7ba686f9e`.
- Built at 2026-10-11T13:17:20Z.

Source: 0baa30b3.

## 20261011-1537-d631d0a

- Published build 20261011-1537-d631d0a (source d631d0a).
- Installer SHA-256: `ab35307b5fe9c25345bdaae8fc7851921230ce5d0851b3f226092e065f9ea54a`.
- Built at 2026-10-11T11:37:36Z.

Source: d631d0af.

## 20261010-1534-6ac6b78

- Published build 20261010-1534-6ac6b78 (source 6ac6b78).
- Installer SHA-256: `57d14a353e0c2c73f47ac8d42ec9e26c397623c8af34a1c7b47f62f3b2f2200b`.
- Built at 2026-10-10T11:34:18Z.

Source: 6ac6b780.

## 20261010-1426-405348d

- Published build 20261010-1426-405348d (source 405348d).
- Installer SHA-256: `71882a412eb56046247ad96cf938b598bc059699d049687ccf94e82d9195277a`.
- Built at 2026-10-10T10:26:44Z.

Source: 405348dc.

## 20261010-1215-d6e2765

- Published build 20261010-1215-d6e2765 (source d6e2765).
- Installer SHA-256: `2ed2297d812e681d42da0c60d66e0bde74166235705791c1182fdbbae2ae2492`.
- Built at 2026-10-10T08:15:52Z.

Source: d6e2765a.

## 20261010-1053-7416160

- Published build 20261010-1053-7416160 (source 7416160).
- Installer SHA-256: `9a02bc01bf13378c96d50f0c39d1698ff3b9d533ec038e00eb17782fa228f55c`.
- Built at 2026-10-10T06:53:22Z.

Source: 74161607.

## 20261001-1114-c292296

- Published build 20261001-1114-c292296 (source c292296).
- Installer SHA-256: `be9b4a36f9a6a792478f074fadc651754aa431a5fcf67429171f0f7cc0749781`.
- Built at 2026-10-01T07:14:51Z.

Source: c2922961.

## 20261001-1018-9bea1a3

- Published build 20261001-1018-9bea1a3 (source 9bea1a3).
- Installer SHA-256: `cf94d9a3911cccbb22488739203f1bfd59fb855f8130b1db32055690d6ec21c0`.
- Built at 2026-10-01T06:19:03Z.

Source: 9bea1a36.

## 20261001-0744-7cdbadf

- Published build 20261001-0744-7cdbadf (source 7cdbadf).
- Installer SHA-256: `40cee6f72ff24db25ef2282f8a07284c5ed676760164015e847463a6b0dc8e87`.
- Built at 2026-10-01T03:44:17Z.

Source: 7cdbadf9.

## 20261001-0443-8abf4aa

- Published build 20261001-0443-8abf4aa (source 8abf4aa).
- Installer SHA-256: `f4048e0d798b0b2ed3b6e1ecff117885354c1da947f8f743b52129b48ee4ec10`.
- Built at 2026-10-01T00:43:30Z.

Source: 8abf4aae.

## 20261001-0330-ec46c1d

- Published build 20261001-0330-ec46c1d (source ec46c1d).
- Installer SHA-256: `c4cc4522552bfb8b625a67a6bbbe6104d5dc25305f1d83ddc6c787307979dc67`.
- Built at 2026-09-30T23:30:27Z.

Source: ec46c1d4.

## 20261001-0259-30b3816

- Published build 20261001-0259-30b3816 (source 30b3816).
- Installer SHA-256: `648436ffa7243fceb9cb0e42bec7b527eb02dbc54ff94d2de104fed7a14ce3e2`.
- Built at 2026-09-30T22:59:22Z.

Source: 30b38168.

## 20261001-0031-666ca06

- Published build 20261001-0031-666ca06 (source 666ca06).
- Installer SHA-256: `65c396882a48efab5fc61637f61c59cdd9b0adc376fa569403bb75271ab64fd1`.
- Built at 2026-09-30T20:31:27Z.

Source: 666ca068.

## 20260930-2323-ee58307

- Published build 20260930-2323-ee58307 (source ee58307).
- Installer SHA-256: `f77c2fbab75ce6d99121fd6a0502fdb325d4858f44020e08ee85f2a0ae5ff4db`.
- Built at 2026-09-30T19:23:57Z.

Source: ee583073.

## 20260930-1525-17689fd

- Published build 20260930-1525-17689fd (source 17689fd).
- Installer SHA-256: `7b9e31837b42f52d2e6afee39712abbe5034b9d168e08cdfa160358045cd1c3b`.
- Built at 2026-09-30T11:19:25Z.

Source: 17689fd0.

## 20260930-1510-ee1f2a2

- Published build 20260930-1510-ee1f2a2 (source ee1f2a2).
- Installer SHA-256: `893e5e36c5c4a0c8ce3980e3965a9f8ac2bb9dca348d442edbf78c4023de01e1`.
- Built at 2026-09-30T10:56:30Z.

Source: ee1f2a23.

## 20260930-1445-31ccb25

- Published build 20260930-1445-31ccb25 (source 31ccb25).
- Installer SHA-256: `ceb7dec5af7fb2f32ea5178fdafa38b1c50f70e7b998b01b9e3695e8fbe08446`.
- Built at 2026-09-30T10:40:39Z.

Source: 31ccb255.

## 20260930-1415-fb28e88

- Published build 20260930-1415-fb28e88 (source fb28e88).
- Installer SHA-256: `1797718c4a5a6f2a73864715377d58eef9e4aea28369a1380b74971377e06ce6`.
- Built at 2026-09-30T10:12:00Z.

Source: fb28e88d.

## 20260930-0955-478da9b

- Published build 20260930-0955-478da9b (source 478da9b).
- Installer SHA-256: `07e618410b983ef30c3b438220671e457da116c0ff92f4f9e6f0c1561c95a9c0`.
- Built at 2026-09-30T05:56:34Z.

Source: 478da9b5.

## 20260929-1604-d5fe348

- Published build 20260929-1604-d5fe348 (source d5fe348).
- Installer SHA-256: `2f7b949acbf0e13fe3fba33a745ee91ef8437b3f37d309ddf198713f3c9a404a`.
- Built at 2026-09-29T12:04:13Z.

Source: d5fe348e.

## 20260929-1451-fe33148

- Published build 20260929-1451-fe33148 (source fe33148).
- Installer SHA-256: `65707daca1ad274a7d2359b93b326c113adfac5e85cc3b5ba5528cbf7e1e2d8e`.
- Built at 2026-09-29T10:51:43Z.

Source: fe331481.

## 20260929-1313-940863f

- Published build 20260929-1313-940863f (source 940863f).
- Installer SHA-256: `eba85911eb56c82fc8cbfb51bc74e622cda31407e4a6fa95f2f3162896130d39`.
- Built at 2026-09-29T09:14:01Z.

Source: 940863f1.

## 20260929-1008-4ccf7bc

- Published build 20260929-1008-4ccf7bc (source 4ccf7bc).
- Installer SHA-256: `40ad1ca59b86d575eca137c3dc9920fe925f49de1a70bb516f022b6cc8977623`.
- Built at 2026-09-29T06:12:59Z.

Source: 4ccf7bc7.

## 20260928-1604-c291be7

- Published build 20260928-1604-c291be7 (source c291be7).
- Installer SHA-256: `1e6baf56aaf7ecf4f0d2c85fa59540a79cf11709153e4cf11bb0435a27097900`.
- Built at 2026-09-28T12:29:18Z.

Source: c291be7d.

## 20260928-1415-8890e2b

- Published build 20260928-1415-8890e2b (source 8890e2b).
- Installer SHA-256: `9c6ff1adefd88f00ac21a9162ff580091113f97b27a4b6cad278c4b4f5270df5`.
- Built at 2026-09-28T10:15:08Z.

Source: 8890e2be.

## 20260925-2022-15e54ba

- Published build 20260925-2022-15e54ba (source 15e54ba).
- Installer SHA-256: `9e2ad88523f19f30974bc1b8aa7c879e49f44b7997116d3fba6affb07a76d353`.
- Built at 2026-09-25T16:22:25Z.

Source: 15e54ba3.

## 20260925-1917-8a93584

- Published build 20260925-1917-8a93584 (source 8a93584).
- Installer SHA-256: `327fcfef5d921371637ec441cefd9beb59fb473ca1f0d1a3585ef474ba07b965`.
- Built at 2026-09-25T15:17:14Z.

Source: 8a935840.

## 20260925-1824-d037032

- Published build 20260925-1824-d037032 (source d037032).
- Installer SHA-256: `182aeabf7167fee8728dec504c586ba983907a797c440f1477a1aaeb08af12af`.
- Built at 2026-09-25T14:24:40Z.

Source: d0370323.

## 20260925-1744-286783f

- Published build 20260925-1744-286783f (source 286783f).
- Installer SHA-256: `cbac8bdf1846ce0db6095bc4aaeced6706079afaaade478b4084b2e77da1321e`.
- Built at 2026-09-25T13:44:23Z.

Source: 286783f9.

## 20260925-1606-058698a

- Published build 20260925-1606-058698a (source 058698a).
- Installer SHA-256: `a2375834dec521769bb18277fec5651af5b47dfe9b5c527625dbf83882e85916`.
- Built at 2026-09-25T12:06:25Z.

Source: 058698a8.

## 20260925-1349-eeb6073

- Published build 20260925-1349-eeb6073 (source eeb6073).
- Installer SHA-256: `3ec3e145ea3d32b0cd947bb0df630d41c0365affa8dcc14e457af9a4f2df9640`.
- Built at 2026-09-25T09:49:19Z.

Source: eeb6073b.

## 20260925-1124-25cecd0

- Published build 20260925-1124-25cecd0 (source 25cecd0).
- Installer SHA-256: `844334ff4e8cc5f2b5f22a23b3c1d141078869af36618f4fcd7fe71c40e6f980`.
- Built at 2026-09-25T07:24:58Z.

Source: 25cecd08.

## 20260925-0050-8316782

- Published build 20260925-0050-8316782 (source 8316782).
- Installer SHA-256: `0e2acfb1bdd9ee7148bd74a8fe22482b8e169dea51ee9fbadc35bdde92b9b21e`.
- Built at 2026-09-24T20:50:55Z.

Source: 83167820.

## 20260924-2354-a68d32d

- Published build 20260924-2354-a68d32d (source a68d32d).
- Installer SHA-256: `60081b97d09154a6a5e6baa1be85cd91bda3bd147945a77014d5620eeb56e1c3`.
- Built at 2026-09-24T19:55:01Z.

Source: a68d32db.

## 20260924-2006-00911b3

- Published build 20260924-2006-00911b3 (source 00911b3).
- Installer SHA-256: `9583856a118ece287e542dc80f94693636d420764a770ec62d84957091c19519`.
- Built at 2026-09-24T16:07:25Z.

Source: 00911b31.

## 20260924-1255-4d88456

- Published build 20260924-1255-4d88456 (source 4d88456).
- Installer SHA-256: `ccae809720f36cafb4d8da89f4b5ebba5ee8655e29e2d9101bfe2f993a51fc2f`.
- Built at 2026-09-24T08:59:16Z.

Source: 4d884564.

## 20260918-1700-b63fdf3

- Published build 20260918-1700-b63fdf3 (source b63fdf3).

## 20260916-2105-b914892

- Published build 20260916-2105-b914892 (source b914892).
- Installer SHA-256: `756863d5e6ba3eed302fbda20daea12fdb4ab3d48380ac1a277d86d2714e2daa`.
- Built at 2026-09-16T16:47:18Z.

Source: b914892d.

## 20260915-0827-577ea41

- Published build 20260915-0827-577ea41 (source 577ea41).
- Installer SHA-256: `922388992a94533f17ae963db25f8f16855df4030aa82c567733cdc7d1ac168e`.
- Built at 2026-09-15T08:26:52Z.

Source: 577ea411.

## 20261120-143339-44754205914-1-7c364326cfec80539087ac8153d5616322a78955

- Home reopens saved Canvas sessions and shows when a filter is hiding work. Home and Workshop use the same saved project and participant names.
- Keyboard shortcuts edited in Settings now apply across the workspace. The appearance preview uses the current workflow.
- The desktop updater defers an update while agent connectors are busy.
- Canvas uses the reviewed BCF version for issue exchange. Approval covers the source, output and selected BCF version. A failed export preserves the previous report.
- Before creating walls, the Revit tool checks that the selected level exists in the open model.
- Known gaps: Verification of a clean Windows installation and the six Settings interactions on that installation is pending.

Source: 7c364326.
