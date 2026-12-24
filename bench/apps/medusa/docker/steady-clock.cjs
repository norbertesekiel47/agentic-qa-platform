// Ours, not upstream: the storefront's server loads this before Next.js.
// Next.js 16.4.5 stamps an expired cache tag with Date.now() and compares the stamp with
// performance.timeOrigin + performance.now(), which doesn't follow corrections of the system's
// clock. While that clock is ahead, the tag hasn't expired yet and the old cart is served once
// more (ADR-0020). So Date.now() reads the same clock here, rounded down so that no stamp is
// ahead of it. Next.js 16.5.0 does this itself: drop this file when the app moves there.
Date.now = () => Math.floor(performance.timeOrigin + performance.now())
