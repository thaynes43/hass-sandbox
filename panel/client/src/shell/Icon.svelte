<script lang="ts">
  // A set is a vocabulary of its own. A name outside it gets the set's neutral shape, never one of the shapes below it.
  // A drawing that comes with the data, as the gateway's own do, takes the place of the name.
  let { name, set, path }: { name?: string; set?: 'subject'; path?: string } = $props()
</script>

<!-- One path a shape, except the sun behind a cloud: forecast.css gives it its own color. -->
<svg viewBox="0 0 24 24" aria-hidden="true"><path data-icon={name} data-set={set} d={path} /><path class="sun" d={name === 'weather-partlycloudy' ? 'M5 10a4 4 0 0 1 7-4M8 1v2M2 3l1.5 1.5M1 8h1' : null} /></svg>

<style>
  /* Static geometry on a 24-unit grid. Unknown names use the panel outline. */
  path[data-icon] { d: path("M5 4h14a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3ZM6 16h12"); }
  path[data-icon="home"] { d: path("M3 11l9-8 9 8M5 10v11h14V10M10 21v-6h4v6"); }
  path[data-icon="back"] { d: path("M15 6l-6 6 6 6"); }
  path[data-icon="next"] { d: path("M9 6l6 6-6 6"); }
  path[data-icon="play"] { d: path("M8 5l11 7-11 7Z"); }
  path[data-icon="pause"] { d: path("M8 5v14m8-14v14"); }
  path[data-icon="trash"] { d: path("M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 4v5m4-5v5"); }
  path[data-icon="close"] { d: path("M6 6l12 12M18 6 6 18"); }
  path[data-icon="swap"] { d: path("M7 4 3 8l4 4M3 8h14m0 4 4 4-4 4m4-4H7"); }
  path[data-icon="undo"] { d: path("M8 5 3 10l5 5M3 10h11a5 5 0 0 1 0 10h-3"); }
  path[data-icon="heart"] { d: path("M12 21l-1.5-1.3C5.4 15.1 2 12 2 8.3 2 5.3 4.4 3 7.4 3c1.8 0 3.5.8 4.6 2.1C13.1 3.8 14.8 3 16.6 3 19.6 3 22 5.3 22 8.3c0 3.7-3.4 6.8-8.5 11.4Z"); }
  path[data-icon="check"] { d: path("M4 12l5 5L20 6"); }
  path[data-icon="alert"] { d: path("M12 3 1 21h22Zm0 7v4m0 3v.1"); }

  /* Theme picker */
  path[data-icon="palette"] { d: path("M12 3a9 9 0 0 0 0 18c1.4 0 2-.9 2-1.9 0-.6-.3-1-.6-1.5-.3-.4-.5-.8-.5-1.3 0-1 .8-1.8 1.8-1.8H17a4 4 0 0 0 4-4c0-4.2-4-7.5-9-7.5ZM7.5 11.5h.1M10 7.5h.1M14.5 7.5h.1M17.3 10.5h.1"); }
  path[data-icon="auto"] { d: path("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 3v18M12 9h8.5M12 15h8.5"); }
  path[data-icon="moon"] { d: path("M20 14.5A8.5 8.5 0 1 1 9.5 4a7.5 7.5 0 0 0 10.5 10.5Z"); }

  /* Home groups */
  path[data-icon="weather"] { d: path("M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10ZM12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4"); }
  path[data-icon="speaker"] { d: path("M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2ZM12 6h.01M16 14a4 4 0 1 1-8 0 4 4 0 1 1 8 0"); }
  path[data-icon="music"] { d: path("M9 17V6l12-3v12M9 10l12-3M3 17a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0M15 15a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0"); }
  path[data-icon="track-back"] { d: path("M19 6v12l-9-6ZM6 6v12"); }
  path[data-icon="track-next"] { d: path("M5 6v12l9-6ZM18 6v12"); }
  path[data-icon="volume"] { d: path("M4 9v6h4l5 4V5L8 9ZM16.5 9a4 4 0 0 1 0 6M19 6.5a8 8 0 0 1 0 11"); }
  path[data-icon="muted"] { d: path("M4 9v6h4l5 4V5L8 9ZM17 9.5l5 5m0-5-5 5"); }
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
  path[data-icon="plex"] { d: path("M5 1h14q4 0 4 4v14q0 4-4 4H5q-4 0-4-4V5q0-4 4-4ZM5 2q-3 0-3 3v14q0 3 3 3h14q3 0 3-3V5q0-3-3-3ZM8 5h5l5 7-5 7H8l5-7Z"); }
  path[data-icon="calendar-clock"] { d: path("M8 20H5q-2 0-2-2V6q0-2 2-2h13q2 0 2 2v3M7 2v4m9-4v4M3 9h16M22 17a5 5 0 1 1-10 0 5 5 0 1 1 10 0M17 14v3l2 1"); }
  path[data-icon="clock-alert"] { d: path("M10 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16ZM10 8v4.5l3 2M21 7v6m0 4v.1"); }
  path[data-icon="photos"] { d: path("M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM3 16l5-5 5 5 3-3 5 5M15 9h.1"); }
  path[data-icon="health"] { d: path("M2 12h5l3-9 4 18 3-9h5"); }

  /* Weather conditions. Sunny, clear-night and exceptional use weather, moon and alert. */
  path[data-icon="weather-cloudy"] { d: path("M7 19a5 5 0 0 1-1-10 7 7 0 0 1 13 2 4 4 0 0 1-1 8Z"); }
  path[data-icon="weather-partlycloudy"] { d: path("M7 21a4 4 0 0 1 0-8 5.5 5.5 0 0 1 11 1 3.5 3.5 0 0 1 0 7Z"); }
  path[data-icon="weather-partlycloudy-night"] { d: path("M7 21a4 4 0 0 1 0-8 5.5 5.5 0 0 1 11 1 3.5 3.5 0 0 1 0 7ZM3.5 9.5A5 5 0 0 1 8 2a4.5 4.5 0 0 0 5 4.5"); }
  path[data-icon="weather-fog"] { d: path("M4 11a3 3 0 0 1 3-4 5 5 0 0 1 10 0 3 3 0 0 1 3 4M2 14h12m3 0h5M5 17.5h14M2 21h5m3 0h12"); }
  path[data-icon="weather-rainy"] { d: path("M6 15a4 4 0 0 1 0-8 6 6 0 0 1 12 1 3.5 3.5 0 0 1 0 7ZM8 18l-1 2m6-2-2 4m6-4-1 2"); }
  path[data-icon="weather-pouring"] { d: path("M6 15a4 4 0 0 1 0-8 6 6 0 0 1 12 1 3.5 3.5 0 0 1 0 7ZM6 17l-2 4m6-4-2 5m6-5-2 5m6-5-2 5m6-5-2 4"); }
  path[data-icon="weather-hail"] { d: path("M6 15a4 4 0 0 1 0-8 6 6 0 0 1 12 1 3.5 3.5 0 0 1 0 7ZM7 18a1 1 0 1 0 .01 0M12 20a1 1 0 1 0 .01 0M17 18a1 1 0 1 0 .01 0"); }
  path[data-icon="weather-lightning"] { d: path("M14 2 4 14h7l-1 8 10-13h-7Z"); }
  path[data-icon="weather-lightning-rainy"] { d: path("M7 14H6a4 4 0 0 1 0-8 6 6 0 0 1 12 1 3.5 3.5 0 0 1 0 7h-1M13 10l-4 6h5l-4 6M6 17l-1 3m13-3-1 3"); }
  path[data-icon="weather-snowy"] { d: path("M12 2v20M9 4l3 3 3-3M9 20l3-3 3 3M3 7l18 10M3 10l4-1-1-4m12 14-1-4 4-1M3 17 21 7M3 14l4 1-1 4M18 5l-1 4 4 1"); }
  path[data-icon="weather-snowy-rainy"] { d: path("M6 14a4 4 0 0 1 0-8 6 6 0 0 1 12 1 3.5 3.5 0 0 1 0 7ZM8 16v6m-3-4.5 6 3m-6 0 6-3M16 17l-2 4m6-4-1 2"); }
  path[data-icon="weather-windy"] { d: path("M3 8h9a3 3 0 1 0-3-3M2 12h17a3 3 0 1 0-2-5M5 16h9a3 3 0 1 1-3 3"); }
  path[data-icon="weather-windy-variant"] { d: path("M5 11a3 3 0 0 1 2-5 5 5 0 0 1 10 1 3 3 0 0 1 3 4M2 15h12a2 2 0 1 0-2-2M6 19h13a2 2 0 1 0 0-4"); }

  /* Access readings. Closed garage, locked, closed door and jammed reuse garage, locks, doors and alert. */
  path[data-icon="access-unavailable"] { d: path("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM5.6 18.4 18.4 5.6"); }
  path[data-icon="access-unknown"] { d: path("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM9 9a3 3 0 0 1 6 0c0 2-3 2-3 4m0 3v.1"); }
  path[data-icon="lock-open"] { d: path("M7 10h10a3 3 0 0 1 3 3v5a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3v-5a3 3 0 0 1 3-3ZM7 10V7a5 5 0 0 1 10 0m-5 8v2"); }
  path[data-icon="lock-moving"] { d: path("M5 8a8 8 0 0 1 13-3l3 3m0-5v5h-5M19 16a8 8 0 0 1-13 3l-3-3m0 5v-5h5"); }
  path[data-icon="garage-open"] { d: path("M2 21V7l10-5 10 5v14M6 21V10h12v11M6 12h12M3 21h18"); }
  path[data-icon="garage-opening"] { d: path("M2 21V7l10-5 10 5v14M6 21V10h12v11M6 13h12m-6 3v6m-3-3 3-3 3 3"); }
  path[data-icon="garage-closing"] { d: path("M2 21V7l10-5 10 5v14M6 21V10h12v11M6 13h12m-6 3v6m-3-3 3 3 3-3"); }
  path[data-icon="entry-down"] { d: path("M12 4v16m-7-7 7 7 7-7"); }
  path[data-icon="entry-stop"] { d: path("M5 5h14v14H5Z"); }
  path[data-icon="entry-up"] { d: path("M12 20V4m-7 7 7-7 7 7"); }
  path[data-icon="door-open"] { d: path("M3 21h18M6 21V3h12v18M8 5l7 3v14l-7-3V5Zm4 8h.1"); }
  path[data-icon="access-note"] { d: path("M6 3h12v18H6V3Zm3 5h6m-6 4h6m-6 4h4"); }

  /* Room groups */
  path[data-icon="lights"] { d: path("M9 18h6m-5 3h4M12 3a6 6 0 0 0-4 10.5c.7.7 1 1.5 1 2.5h6c0-1 .3-1.8 1-2.5A6 6 0 0 0 12 3Z"); }
  path[data-icon="switches"] { d: path("M8 7h8a5 5 0 0 1 0 10H8A5 5 0 0 1 8 7ZM13.5 12a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0"); }
  path[data-icon="sensors"] { d: path("M2 12h5l3-9 4 18 3-9h5"); }
  path[data-icon="covers"] { d: path("M3 4h18M5 4v16h14V4M5 9h14M5 14h14m-7 0v4"); }
  path[data-icon="media"] { d: path("M9 17V6l12-3v12M9 10l12-3M3 17a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0M15 15a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0"); }
  path[data-icon="doors"] { d: path("M3 21h18M6 21V3h12v18M14 12h1"); }
  path[data-icon="fans"] { d: path("M12 12c0-5 1-8 4-8s3 5-4 8Zm0 0c5 0 8 1 8 4s-5 3-8-4Zm0 0c0 5-1 8-4 8s-3-5 4-8Zm0 0c-5 0-8-1-8-4s5-3 8 4Z"); }
  path[data-icon="scenes"] { d: path("M12 2l3 7 7 1-5 5 1 7-6-4-6 4 1-7-5-5 7-1Z"); }

  /* UniFi Connect dock, in navigation order. Stroke outlines for the Bubble sub-button icons. */
  path[data-icon="shed"] { d: path("M3 21V9l9-6 9 6v12ZM3 9h18M8 9l4-6 4 6M12 21v-4q-5 0-5-5 5 0 5 5 0-5 5-5 0 5-5 5"); }
  path[data-icon="front-yard"] { d: path("M12 2v2M5 8l7-4 7 4ZM7 8l2 7h6l2-7M12 15v7M9 22h6"); }
  path[data-icon="back-yard"] { d: path("M2 20h20M7 20q0-5-5-9 7 1 9 9M10 15Q9 9 6 5q6 2 7 9M12 20Q13 9 21 5q-4 5-4 10M16 20q1-6 6-7-3 3-3 7"); }
  path[data-icon="driveway-garage"] { d: path("M7 3 2 21M17 3l5 18M12 3v2m0 4v3m0 4v5"); }
  path[data-icon="entrance"] { d: path("M12 2a2 2 0 1 0 0 4 2 2 0 1 0 0-4ZM12 6v15M7 21h10M4 9a4 4 0 0 0 8 1 4 4 0 0 0 8-1"); }
  path[data-icon="kitchen-dining"] { d: path("M2 10h20M4 10v11h16V10M12 10v11M8 14h1m6 0h1M6 10V6a3 3 0 0 1 6 0v1"); }
  path[data-icon="living-room"] { d: path("M4 10V8q0-3 3-3h10q3 0 3 3v2M12 5v9M2 16v-4a2 2 0 0 1 4 0v2h12v-2a2 2 0 0 1 4 0v4q0 2-2 2H4q-2 0-2-2ZM5 18v2m14-2v2"); }
  path[data-icon="study-foyer"] { d: path("M12 3a6.5 6.5 0 1 0 0 13 6.5 6.5 0 1 0 0-13ZM9 15l6-11M6.5 6.5l11 6M5 2.5a9.9 9.9 0 0 0 14 14M12 19.5V22m-4 0h8"); }
  path[data-icon="primary"] { d: path("M4 12V6q0-2 2-2h12q2 0 2 2v6M7 12V8h10v4M12 8v4M2 20v-6q0-2 2-2h16q2 0 2 2v6M2 17h20"); }
  path[data-icon="cloffice"] { d: path("M2 11h20M4 11v10m16 0V11M13 11v8h7m-7-4h7M5 11V4h4M7 7l1-3h3l1 3Z"); }
  path[data-icon="kids-bedrooms"] { d: path("M3 3v18M21 3v18M3 9h18M3 18h18M3 6h5v3M3 15h5v3M15 9v12M15 13h6"); }
  path[data-icon="bed-bath-beyond"] { d: path("M2 17h4l-4 5h4M8 10h5l-5 6h5M15 2h7l-7 7h7"); }

  /* School subjects, by the publisher's icon token. The first rule is the neutral ring for any other token. */
  path[data-set][data-icon] { d: path("M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10Z"); }
  path[data-set][data-icon="school"] { d: path("M2 9l10-5 10 5-10 5ZM6 11v5q6 4 12 0v-5M22 9v6"); }
  path[data-set][data-icon="food"] { d: path("M3 3v5q0 4 4 4t4-4V3M7 3v18M20 3q-5 1-5 11h5Zm0 11v7"); }
  path[data-set][data-icon="account-group"] { d: path("M12 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM6 20v-1a6 6 0 0 1 12 0v1M5 8a2.5 2.5 0 1 0 0 5M2 19a4 4 0 0 1 2.5-3.7M19 8a2.5 2.5 0 1 1 0 5M22 19a4 4 0 0 0-2.5-3.7"); }
  path[data-set][data-icon="drama-masks"] { d: path("M4 4h16v7a8 8 0 0 1-16 0ZM8 9h2m4 0h2M9 14q3 2 6 0"); }
  path[data-set][data-icon="palette"] { d: path("M12 3a9 9 0 0 0 0 18c1.4 0 2-.9 2-1.9 0-.6-.3-1-.6-1.5-.3-.4-.5-.8-.5-1.3 0-1 .8-1.8 1.8-1.8H17a4 4 0 0 0 4-4c0-4.2-4-7.5-9-7.5ZM7.5 11.5h.1M10 7.5h.1M14.5 7.5h.1M17.3 10.5h.1"); }
  path[data-set][data-icon="calculator-variant"] { d: path("M6 3h12a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM8 7h8M8 12h.1m3.9 0h.1m3.9 0h.1M8 16h.1m3.9 0h.1m3.9 0h.1"); }
  path[data-set][data-icon="book-open-page-variant"] { d: path("M2 5q5-2 10 1 5-3 10-1v15q-5-2-10 1-5-3-10-1Zm10 1v15"); }
  path[data-set][data-icon="flask"] { d: path("M9 3h6M10 3v6L4.5 19a1.5 1.5 0 0 0 1.3 2h12.4a1.5 1.5 0 0 0 1.3-2L14 9V3M7.5 15h9"); }
  path[data-set][data-icon="earth"] { d: path("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM3 12h18M12 3q-4 4.5-4 9t4 9m0-18q4 4.5 4 9t-4 9"); }
  path[data-set][data-icon="translate"] { d: path("M3 5h10M8 3v2m3.5 0Q10 11 4 14m2-6q2 4 6 5.5M13 21l4-10 4 10m-6.5-3h5"); }
  path[data-set][data-icon="run"] { d: path("M12 4a2 2 0 1 0 4 0 2 2 0 1 0-4 0M7 11l2-3 4-.5 3.5 2.5 2.5-1M13 7.5 11 13l3.5 2.5-.5 5M11 13l-2.5 4h-4"); }
  path[data-set][data-icon="heart-pulse"] { d: path("M12 20C5 15 3 11.5 3 8.5A4.5 4.5 0 0 1 12 7a4.5 4.5 0 0 1 9 1.5c0 3-2 6.5-9 11.5ZM6 12h3l2-3 2 5 1.5-2H18"); }
  path[data-set][data-icon="cog"] { d: path("M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM12 5a7 7 0 1 0 0 14 7 7 0 0 0 0-14ZM12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2"); }
  path[data-set][data-icon="laptop"] { d: path("M5 5h14a1 1 0 0 1 1 1v10H4V6a1 1 0 0 1 1-1ZM2 19h20"); }
  path[data-set][data-icon="trumpet"] { d: path("M2 12h13q4-1 6-5v10q-2-4-6-5M7 8v4m2.5-4v4M12 8v4M5 12v2a2 2 0 0 0 2 2h5a2 2 0 0 0 2-2v-2"); }
  path[data-set][data-icon="microphone-variant"] { d: path("M12 2a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3ZM5 11a7 7 0 0 0 14 0M12 18v4M9 22h6"); }
  path[data-set][data-icon="violin"] { d: path("M12 2v7M10 2h4M12 9c-3 0-4 2-3 4-2 1-3 3-3 5a6 4 0 0 0 12 0c0-2-1-4-3-5 1-2 0-4-3-4ZM10 16h4"); }
  path[data-set][data-icon="music"] { d: path("M9 17V6l12-3v12M9 10l12-3M3 17a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0M15 15a3 2.5 0 1 0 6 0 3 2.5 0 1 0-6 0"); }
  path[data-set][data-icon="library"] { d: path("M3 9l9-6 9 6ZM5 9v9m4.7-9v9m4.6-9v9M19 9v9M4 18h16M3 21h18"); }
  path[data-set][data-icon="puzzle-outline"] { d: path("M4 7h4.5a2.5 2.5 0 1 1 5 0H18v4.5a2.5 2.5 0 1 1 0 5V21H4Z"); }
</style>
