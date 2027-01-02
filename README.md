# Clicks

Clicks a random point inside a box you choose, whenever a matching Windows notification arrives.

## Get the app

1. Open the **Actions** tab of this repo.
2. Open the latest **Build Windows app** run (green tick).
3. Download **Clicks-windows** under Artifacts, unzip it and run `Clicks.exe`.

Windows may warn about an unsigned app. Choose **More info**, then **Run anyway**.

## Use it

1. Run `Clicks.exe` and press **Select box (in 5 s)**.
2. Switch to the virtual desktop with your task and wait. When the screen dims, click the top-left corner, then the bottom-right. Esc cancels. **Ctrl+Shift+S** does the same without the wait.
3. Type a word that appears in your task notification (the site name works well).
4. Press **Test in 5 s**, switch to your other desktop and watch.
5. Press **Start**. **Ctrl+Shift+P** stops and starts it.

## Virtual screen (no desktop switching)

One-time setup:

1. From the [official releases page](https://github.com/VirtualDrivers/Virtual-Display-Driver/releases), download `VirtualDriverControl-...-x64.exe`, run it and click **Download & install**.
2. Open **Settings > System > Display** and choose **Extend these displays**. Keep your real screen as the main display.

Each session:

1. Put the task in its own browser window. Press **Win+Tab**, right-click it and choose **Show this window on all desktops**.
2. In Clicks, press **Send window (in 5 s)** and click the task window.
3. Press **Select box on it** and click the two corners on the preview.
4. Type the notification word, press **Test in 5 s**, then **Start**.

Your view stays where it is. The mouse jumps away for about a tenth of a second, so a keystroke typed right then can reach the task window.

## Seeing and using the task

- **Live view** opens a small always-on-top picture of the virtual screen. Clicking it clicks the same spot there. It does not forward scrolling, dragging or typing.
- **Ctrl+Shift+H** moves the task window to your screen, and back again. Automatic clicks are skipped while it is on your screen.

## Reusing a box

After selecting, type a name next to **Saved box** and press **Save**. Pick a name from the list to load it. The last one used loads when the app starts.

## Good to know

- It clicks the same screen position every time, on the desktop where you selected the box, whatever window is there.
- For a box on your main screen, it switches desktops even if you are typing or using the mouse, then switches back.
- After adding, removing or reordering desktops, select the box again.
- Browser notifications must show as Windows notifications.
- Notification detection reads Windows' local notification database.
