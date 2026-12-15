<script lang="ts">
  let { name }: { name: string } = $props()
</script>

<svg viewBox="0 0 24 24" aria-hidden="true"><path data-icon={name} /></svg>

<style>
  /* Static geometry on a 24-unit grid. Unknown names use the panel outline. */
  path[data-icon] { d: path("M5 4h14a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3ZM6 16h12"); }
  path[data-icon="home"] { d: path("M3 11l9-8 9 8M5 10v11h14V10M10 21v-6h4v6"); }
  path[data-icon="back"] { d: path("M15 6l-6 6 6 6"); }
  path[data-icon="next"] { d: path("M9 6l6 6-6 6"); }
  path[data-icon="swap"] { d: path("M7 4 3 8l4 4M3 8h14m0 4 4 4-4 4m4-4H7"); }
  path[data-icon="undo"] { d: path("M8 5 3 10l5 5M3 10h11a5 5 0 0 1 0 10h-3"); }
  path[data-icon="check"] { d: path("M4 12l5 5L20 6"); }
  path[data-icon="alert"] { d: path("M12 3 1 21h22Zm0 7v4m0 3v.1"); }

  /* Theme picker */
  path[data-icon="palette"] { d: path("M12 3a9 9 0 0 0 0 18c1.4 0 2-.9 2-1.9 0-.6-.3-1-.6-1.5-.3-.4-.5-.8-.5-1.3 0-1 .8-1.8 1.8-1.8H17a4 4 0 0 0 4-4c0-4.2-4-7.5-9-7.5ZM7.5 11.5h.1M10 7.5h.1M14.5 7.5h.1M17.3 10.5h.1"); }
  path[data-icon="auto"] { d: path("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 3v18M12 9h8.5M12 15h8.5"); }
  path[data-icon="moon"] { d: path("M20 14.5A8.5 8.5 0 1 1 9.5 4a7.5 7.5 0 0 0 10.5 10.5Z"); }

  /* Home groups */
  path[data-icon="weather"] { d: path("M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10ZM12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4"); }
  path[data-icon="music"] { d: path("M9 17V6l12-3v12M9 10l12-3M3 17a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0M15 15a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0"); }
  path[data-icon="notifications"] { d: path("M3 18c5-4 0-13 9-14 9 1 4 10 9 14ZM10 21h4M12 2v2"); }
  path[data-icon="garage"] { d: path("M2 21V7l10-5 10 5v14M6 21V10h12v11M6 14h12M6 18h12"); }
  path[data-icon="locks"] { d: path("M7 10h10a3 3 0 0 1 3 3v5a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3v-5a3 3 0 0 1 3-3ZM7 10V7a5 5 0 0 1 10 0v3m-5 5v2"); }
  path[data-icon="cameras"] { d: path("M5 6h8a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3V9a3 3 0 0 1 3-3ZM16 10l6-3v10l-6-3"); }
  path[data-icon="climate"] { d: path("M8 14V5a3 3 0 0 1 6 0v9a5 5 0 1 1-6 0ZM11 10v8M18 5h3m-3 4h2"); }
  path[data-icon="countdown"] { d: path("M6 2h12M6 22h12M7 2v4l5 6 5-6V2M7 22v-4l5-6 5 6v4"); }
  path[data-icon="timers"] { d: path("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 7v6l4 2"); }
  path[data-icon="lunch"] { d: path("M3 3v5q0 4 4 4t4-4V3M7 3v18M20 3q-5 1-5 11h5Zm0 11v7"); }
  path[data-icon="schedule"] { d: path("M2 5q5-2 10 1 5-3 10-1v15q-5-2-10 1-5-3-10-1Zm10 1v15"); }
  path[data-icon="board"] { d: path("M4 4h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1ZM7 9h3m3 0h4M7 13h6m3 0h1M9 21h6"); }
  path[data-icon="calendar"] { d: path("M6 5h12a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3ZM7 3v4m10-4v4M3 11h18m-13 5h3"); }
  path[data-icon="movies"] { d: path("M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1ZM8 4v16m8-16v16M3 9h5m-5 6h5m8-6h5m-5 6h5"); }
  path[data-icon="photos"] { d: path("M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM3 16l5-5 5 5 3-3 5 5M15 9h.1"); }
  path[data-icon="health"] { d: path("M2 12h5l3-9 4 18 3-9h5"); }

  /* Room groups */
  path[data-icon="lights"] { d: path("M9 18h6m-5 3h4M12 3a6 6 0 0 0-4 10.5c.7.7 1 1.5 1 2.5h6c0-1 .3-1.8 1-2.5A6 6 0 0 0 12 3Z"); }
  path[data-icon="switches"] { d: path("M8 7h8a5 5 0 0 1 0 10H8A5 5 0 0 1 8 7ZM13.5 12a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0"); }
  path[data-icon="sensors"] { d: path("M2 12h5l3-9 4 18 3-9h5"); }
  path[data-icon="covers"] { d: path("M3 4h18M5 4v16h14V4M5 9h14M5 14h14m-7 0v4"); }
  path[data-icon="media"] { d: path("M9 17V6l12-3v12M9 10l12-3M3 17a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0M15 15a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0"); }
  path[data-icon="doors"] { d: path("M3 21h18M6 21V3h12v18M14 12h1"); }
  path[data-icon="fans"] { d: path("M12 12c0-5 1-8 4-8s3 5-4 8Zm0 0c5 0 8 1 8 4s-5 3-8-4Zm0 0c0 5-1 8-4 8s-3-5 4-8Zm0 0c-5 0-8-1-8-4s5-3 8 4Z"); }
  path[data-icon="scenes"] { d: path("M12 2l3 7 7 1-5 5 1 7-6-4-6 4 1-7-5-5 7-1Z"); }

  /* Rooms, by slug */
  path[data-icon="shed"] { d: path("M2 10l10-7 10 7M4 9v12h16V9M9 21v-8h6v8"); }
  path[data-icon="front-yard"] { d: path("M12 17v5M6 17a4 4 0 0 1-1-8 7 7 0 0 1 14 0 4 4 0 0 1-1 8Z"); }
  path[data-icon="back-yard"] { d: path("M5 18C-2 4 15 6 21 3q0 20-16 15Zm-2 3 12-11"); }
  path[data-icon="driveway-garage"] { d: path("M2 21V7l10-5 10 5v14M6 21V10h12v11M6 14h12M6 18h12"); }
  path[data-icon="entrance"] { d: path("M3 21h18M6 21V3h12v18M14 12h1"); }
  path[data-icon="kitchen-dining"] { d: path("M3 3v5q0 4 4 4t4-4V3M7 3v18M20 3q-5 1-5 11h5Zm0 11v7"); }
  path[data-icon="living-room"] { d: path("M5 10V7q0-3 3-3h8q3 0 3 3v3M5 19v2m14-2v2M2 16v-4a2.5 2.5 0 0 1 5 0v2h10v-2a2.5 2.5 0 0 1 5 0v4q0 3-3 3H5q-3 0-3-3Z"); }
  path[data-icon="study-foyer"] { d: path("M2 5q5-2 10 1 5-3 10-1v15q-5-2-10 1-5-3-10-1Zm10 1v15"); }
  path[data-icon="primary"] { d: path("M2 5v15M2 17h20v3m0-3v-5q0-3-3-3h-7v8M4.5 11a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0"); }
  path[data-icon="cloffice"] { d: path("M6 3h12a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM12 12v4M2 16h20M4 16v5m16-5v5"); }
  path[data-icon="kids-bedrooms"] { d: path("M12 2l3 7 7 1-5 5 1 7-6-4-6 4 1-7-5-5 7-1Z"); }
  path[data-icon="bed-bath-beyond"] { d: path("M2 11h20M4 11v3q0 5 5 5h6q5 0 5-5v-3M7 19l-1 2m11-2 1 2M5 11V5a3 3 0 0 1 6 0"); }
</style>
