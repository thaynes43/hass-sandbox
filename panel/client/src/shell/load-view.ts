// What a page links and what a view has asked for. Styles that are on their way carry their promise.
const files = new Map<string, Promise<void> | undefined>()

/**
 * Loads a view with the files it needs. The build calls it for every `import()`, in place of
 * Vite's own helper. That one also serves old browsers, nonces and page-wide listeners, which
 * the Panel does not have, and it takes 500 bytes more on Home.
 *
 * A script is only asked for ahead of its import. A view waits for its styles, so it never
 * shows without them. Styles that did not load are asked for again with the next attempt. They
 * then stand last in the head, and not in their first place as with Vite's helper.
 *
 * The names in `needs` are relative to `from`. Without it they are relative to the file this stands in: all files
 * of a build are in one folder, and the build then leaves the address out of each call.
 */
export function loadView<View>(view: () => Promise<View>, needs: readonly string[] = [], from = import.meta.url): Promise<View> {
  // The page's own styles are here. A second copy would come after those of the views and win.
  if (!files.size) for (const { href } of document.querySelectorAll('link')) files.set(href, undefined)
  return Promise.all(needs.map(name => {
    const { href } = new URL(name, from)
    if (!files.has(href)) {
      const link = document.createElement('link')
      const styles = href.endsWith('.css')
      link.rel = styles ? 'stylesheet' : 'modulepreload'
      link.crossOrigin = ''
      link.href = href
      files.set(href, styles ? new Promise((resolve, reject) => {
        link.onload = () => resolve()
        link.onerror = () => {
          link.remove()
          files.delete(href)
          reject(new Error(`Could not load ${href}`))
        }
      }) : undefined)
      document.head.append(link)
    }
    return files.get(href)
  })).then(view)
}
