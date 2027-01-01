# Clicks

Clicks a random point inside a box you choose, whenever a matching Windows notification arrives.

## Get the app

1. Open the **Actions** tab of this repo.
2. Open the latest **Build Windows app** run (green tick).
3. Download **Clicks-windows** under Artifacts, unzip it and run `Clicks.exe`.

Windows may warn about an unsigned app. Choose **More info**, then **Run anyway**.

## Use it

1. Run `Clicks.exe`.
2. Switch to the virtual desktop with your task. Press **Ctrl+Shift+S**, click the top-left corner, then the bottom-right. Esc cancels.
3. Type a word that appears in your task notification (the site name works well).
4. Press **Test in 5 s**, switch to your other desktop and watch.
5. Press **Start**. **Ctrl+Shift+P** stops and starts it.

## The two click modes

- **Switch, click, switch back** (default): the screen jumps to your task for about a second, clicks and returns. It waits until you stop typing or moving the mouse. Keep a window open on the desktop you work on, so it has somewhere to return to.
- **Background click**: nothing moves, but some programs, browsers especially, ignore clicks sent this way. Use it only if the test works.

## Good to know

- Keep the task in its own browser window, as the active tab.
- After closing that window or changing the page layout, select the box again.
- Browser notifications must show as Windows notifications.
- Notification detection reads Windows' local notification database.
