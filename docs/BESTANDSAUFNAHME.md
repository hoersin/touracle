# Bestandsaufnahme Touracle 2.0

**Stand:** 2026-12-05
**Commit:** `113c5e25f921af0ddc540a779129c26387020ebe` (Branch `feature/tourbook-pdf-redesign`)
**Grundlage:** ausschließlich Code und laufendes Programm. Die Dateien `docs/*.md` und `project/README.md` wurden nur für den Abschnitt „Abweichungen zur Doku“ herangezogen.

## Vorgehen

1. Ein isolierter Server lief mit dem Code dieses Commits (`PORT=5097 .venv/bin/python project/backend/app.py`). Der Arbeitsbaum enthielt nicht committete Änderungen außerhalb von Frontend und Backend: `docs/TOUR_SLOT_OPTIMIZER_PLAN.md`, `.pyc` und Session-Daten.
2. Ein automatisierter Browser (Playwright/Chromium, 1600×1000) hat jede Funktion bedient. Zum Test diente die Route `project/data/2026-02-13_…_von Montpellier nach Bayonne.gpx` (1.060 km). Wetter kam im Standardmodus aus den Offline-Kacheln, Referenzjahr 2025. Bei keinem Durchlauf trat ein JavaScript-Fehler (`pageerror`) auf.
3. Im Code wurde für jede Funktion geprüft, ob ein UI-Element vorhanden und verdrahtet ist, ob der Aufruf erreicht wird und ob ein Schalter sie abschaltet.

**Statuswerte**
- **aktiv:** in der Oberfläche erreichbar und funktionsfähig.
- **im Code, aber nicht erreichbar:** Der Code ist vorhanden, wird aus der Oberfläche aber nicht erreicht. Gründe sind ein verstecktes Element, ein fest abgeschalteter Zweig oder ein Endpunkt ohne Aufrufer.
- **entfernt:** Die Funktion ist dokumentiert oder war früher vorhanden, im aktuellen Code fehlt sie.

Ein Hinweis „nicht live getestet“ bedeutet: Die Funktion ist im Code verdrahtet, wurde im Browser aber nicht ausgelöst. Gründe waren ein externes API-Kontingent oder ein nativer Dialog.

Abkürzungen: `map.js` = `project/frontend/map.js`, `index.html` = `project/frontend/index.html`, `app.py` = `project/backend/app.py`.

## Übersicht der Oberfläche

Die Kopfzeile der Seitenleiste enthält drei Modi: **Explore** (`#navClimate`, Startmodus), **Tour Planning** (`#navTour`) und **TourBook** (`#navTourBook`). Die Seitenleiste ist in drei Sektoren gegliedert:

1. **Sektor 1:** Klimakarte bzw. Tour mit den Menüs „Tour“ und „Route“ sowie dem Button „Stages“.
2. **Sektor 2:** Referenzdaten bzw. Aufgaben, mit den Tabs Overnight, Weather, Simulation und Analysis.
3. **Sektor 3:** Preferences, aufklappbare Gruppen.

Im TourBook-Modus ersetzt ein Dokumentbereich mit integriertem PDF-Viewer die Karte.

## Funktionstabelle

| Bereich | Funktion | Status | Beleg | Bemerkung |
|---|---|---|---|---|
| Route | GPX-Import über Menü „Tour → Import GPX…“ | aktiv | `#tourProjectImportGpxBtn`, map.js:5350; Upload map.js:10282 → app.py:4631 | Dateiauswahl `.gpx`. Getestet: Route, Profil und Wetter werden automatisch geladen. |
| Route | GPX-Import per Drop-Zone (Preferences → Route & GPX) | aktiv | `#dropZone`, map.js:403 | Klick öffnet die Dateiauswahl; Drag & Drop ist verdrahtet. |
| Route | Mitgelieferte Demo-Route Milano → Rom | entfernt | `project/data/milano_to_rome_demo.gpx` (71 Byte); app.py:126 | Die Datei enthält nur einen Platzhaltertext („GPX file content omitted…“), kein GPX. Der Import scheitert mit „Error parsing XML: not well-formed“. Ohne `GPX_PATH` startet die App ohne Route. |
| Route | Routenübersicht (Start → Ziel, km, Höhenmeter, Fahr-/Ruhetage) | aktiv | `#tourSidebarRouteSummary`, index.html:4739 | Getestet: „Montpellier, FR → Bayonne, FR · 1.060 km · 13.726 m“. |
| Route | Abfahrt, Ankunft, Dauer (1–60 Tage) | aktiv | `#startDate`, `#arrivalDate`, `#tourDays`; map.js:279–284 | Nach dem Import gilt der Standard 01.06., 7 Tage. |
| Route | Tour umkehren | aktiv | `#reverse` (Menü Route), map.js:26994 | Getestet: Danach erscheint „Parameters changed – click Load …“. Die Anzeige Start/Ziel wechselt erst nach dem Neuladen. |
| Route | Ganze Tour auf Karte einpassen | aktiv | `#tourSummaryFitAll`, map.js:454 | Getestet, ohne Fehler. |
| Route | Routenfarben: Etappenfarben / Steigung | aktiv | `[data-route-coloring]`, `#routeColoringMode` (verstecktes Spiegel-Select), map.js:16481 | Getestet, Umschalten auf „gradient“. |
| Route | GPX-Export | aktiv | `#prefsExportGpx`, map.js:27929 | Getestet: Download `montpellier.gpx`. |
| Route | Ortsnamen für Start, Ziel und Etappen (Reverse Geocoding) | aktiv | `/api/location_label` app.py:2696; map.js:19121 | Offline über `reverse_geocoder`/`geonamescache`, Fallback auf Meteostat-Stationen (app.py:2145). |
| Profil | Höhenprofil mit Tagesgrenzen, Tagestemperatur, typischer Spanne, Niederschlag und Wind entlang der Route | aktiv | `#profileCanvas`, `#wmProfileLegend`, index.html:5436–5460 | Alle Ebenen werden gleichzeitig gezeichnet. Getestet mit Screenshot. |
| Profil | Auswahl einer einzelnen Profil-Overlay-Metrik | im Code, aber nicht erreichbar | `#setOverlayMode` in Zeile mit `style="display:none"`, index.html:4963; map.js:5883 | Das Select ist versteckt; das Profil zeigt immer alle Ebenen. |
| Profil | Zusammenfassungskarten (Ø Temperatur, Niederschlag, Gegenwind, Schönwettertage) | aktiv | `#wmProfileCards` | Getestet. „Good-weather days 2/7“ (sonnig/heiter) misst etwas anderes als „Lucky days 7/7“ im Wetter-Tab und „Best weather 7 days“ im PDF. Für Nutzer ist das missverständlich. |
| Profil | Horizontal zoomen (Zoom − / + / Reset) | aktiv | `#profileZoomIn/Out/Reset`, `profile_zoom.js:4` (dynamisch geladen, index.html:5940) | Getestet. |
| Profil | Profilfenster schließen/öffnen, Höhe ziehen | aktiv | `#wmProfileToggle`; `#profileResizeHandle`, map.js:24048 | Getestet: Schließen/Öffnen. |
| Profil | Profil-Cursor ↔ Kartenmarker synchron, Hover-Tooltip an der Route | aktiv | map.js:25754, 17308, 26054 | Der Tooltip erscheint beim Hover über der Route, nicht an beliebiger Kartenstelle. |
| Profil | „Profile-first priming“ (Vorabladen des Profils) | im Code, aber nicht erreichbar | map.js:26649–26650 `if (false && …)` | Fest abgeschaltet, Kommentar „kept code path for reference“. |
| Profil | Debug-Overlays für den Cursor (`DEBUG_CURSOR`, Schrittmodus) | im Code, aber nicht erreichbar | map.js:14273–14275, 26984 | Nur über die Konsole bzw. Tastatur. Der Helfer `setTestDemoSettings` (index.html:5968) sucht einen nicht existierenden Button `#reload`. |
| Etappen | Etappen-Panel (Liste der Tage) ein-/ausblenden | aktiv | `#tourBookShowBtn` → verstecktes `#roadbookToggle` (index.html:5384, map.js:23155, 27647) | Getestet. Das Panel erscheint erst, wenn Wetterdaten geladen sind. |
| Etappen | Etappengrenze im Profil ziehen | aktiv | map.js:8235–8260 (pointerdown), 8105–8130 (Commit) | Getestet: Tag 1 von 151 auf 187 km, Etappenziel wechselt zu Cazilhac. |
| Etappen | Fahr- oder Ruhetag einfügen | aktiv | `.wm-roadbook-insert-zone`, map.js:13329/13348 | Die Buttons sind nur beim Hover sichtbar. Getestet: „7 ride days • 1 rest day“. |
| Etappen | Tag löschen | aktiv | `data-action="delete-day"`, map.js:13193/13771 | Button vorhanden, nicht live getestet. |
| Etappen | Notiz/Annotation pro Tag | aktiv | `data-action="add-annotation"`, map.js:13196/13772 | Button vorhanden, nicht live getestet. |
| Etappen | Automatische Etappennamen | aktiv | `/api/stage_names` app.py:2729; map.js:13622 | Funktioniert, wird aber sehr oft aufgerufen (31–84 Requests pro Testlauf). |
| Etappen | Wetter-Tageskarten an der Route (Temperatur, Symbol, Regen, Lucky-Day-Punkt, Wochentag) | aktiv | Leaflet-Tooltips; map.js:11905 ff. | Getestet: 7 Karten. |
| Wetter | Route-Wetter laden (Standard: Offline-Kacheln) | aktiv | `#fetchWeather` map.js:27452 → `/api/map_stream` app.py:5486 (SSE) | Getestet: „stations 20/20 (offline 20)“. Fortschrittsbalken und `#sseStatus` aktiv. |
| Wetter | Laden abbrechen | aktiv | `#stopWeather` map.js:27469 | Nur während des Ladens sichtbar (map.js:26574). |
| Wetter | Quelle Historisch / Forecast | aktiv | `#tourWeatherModeClimate/Forecast`, map.js:282 | Forecast ist nur aktiv, wenn die ganze Tour in den nächsten 14 Tagen liegt; im Test korrekt deaktiviert. |
| Wetter | Referenzjahre (Alle, Letzte drei, 2025 … 2021) | aktiv | `#tourWeatherYears`; dieselbe Auswahl wie in Explore (`#setStrategicYears`) | Getestet. |
| Wetter | Routenwetter-Modus Premium (Tag für Tag über Open-Meteo) | aktiv | `#weatherQuality` map.js:6450, 14148 | Nicht live getestet (Open-Meteo-Kontingent wird vom Afrika-Download genutzt). |
| Wetter | Wetterzusammenfassung (Ø Temp., Regen, Ø Wind, Lucky days) | aktiv | `#tourWeatherSummary` | Getestet. |
| Wetter | Lucky-Day-Kriterien (Temperaturbereich, max. Regen, max. Gegen-/Rückenwind) | aktiv | `#setTempCold/Hot`, `#setRainHigh`, `#setWindHeadComfort`, `#setWindTailComfort` | In Preferences → Weather Preferences. |
| Wetter | Stationsabstand | aktiv | `#setStepKm` (5–200 km) | Preferences → Route & GPX. |
| Wetter | Windgewichtung (relativ zur Route / richtungsunabhängig) | aktiv | `#setWindWeighting`, map.js:23477/23543 | ⚠ Der Wert wird nur gespeichert und nirgends ausgewertet (Frontend und Backend durchsucht). Die Einstellung ist wirkungslos. |
| Wetter | „Active time“ (Tageszeitfenster für Werte der aktiven Stunden) | entfernt | map.js:361 sucht `#setActiveHourStart`; das Element fehlt in index.html. Der Wert `activeHours` wird nur noch als Einstellung mitgeführt (map.js:14105). | Die Oberfläche bietet keine Wahl mehr; alle Werte gelten für 24 h bzw. die festen Tagesstunden der Offline-Daten. |
| Wetter | Details zum Wetter-Stream | aktiv | `#progressDetails`, index.html:5155 | Preferences → Weather Preferences. |
| Wetter | Online-Fallback Meteostat bei Open-Meteo-Ausfall | aktiv | `weather_openmeteo.py:511/629` → `weather_meteostat.py` | Nur im Online-Pfad; nicht live getestet. |
| Explore | Klimakarte mit Overlay Temperatur / Niederschlag / Wind / Keins | aktiv | `#exploreOverlaySelect` map.js:22817; `/api/strategic_grid` app.py:2829 | Getestet, alle vier Optionen. |
| Explore | Zeitraum Jahr / Quartal / Monat | aktiv | `.wm-prefs-time-button` map.js:22811 | Getestet: Juli, Q2. |
| Explore | Referenzjahre (7 exklusive Optionen) | aktiv | `#setStrategicYears` map.js:15270 | Getestet: „All years“ ergibt „2021–2025“. |
| Explore | Windvisualisierung (Strömungslinien und dominante Richtungen) | aktiv | `#strategicWindOn` map.js:23208; Windrosen map.js:21501 | Getestet. Pfeile zeigen in Windrichtung (downwind). |
| Explore | Klimaprofil eines Orts per Klick (Monatsdiagramme Temperatur/Niederschlag, 12 Windrosen) | aktiv | `/api/explore/climate_profile` app.py:3623; map.js:9483 | Getestet: Klick auf Palaja, FR. Beim Start wird Freiburg vorbelegt. |
| Explore | Cursor-Tooltip mit Klimawerten | aktiv | map.js:19077 | — |
| Explore | Legende in der Karte | aktiv | map.js:15430 | Vor dem Laden einer Route ist in Explore zusätzlich die Legende „Tour Weather“ sichtbar. |
| Explore | Platzhalter „Landscape & Nature – future extension“ | im Code, aber nicht erreichbar | i18n `climate.futureLandscape` | Nur angekündigt, keine Funktion. |
| Explore | Saison-Zeitleiste (Play Season, Schritt vor/zurück, Today, Bereichsregler) | im Code, aber nicht erreichbar | `#strategicTimeline` index.html:5339; CSS `display:none` index.html:1011 und 1024; Handler map.js:23319, 23410 | Wird in keinem Modus eingeblendet. Ersetzt durch die Zeitraum-Buttons. |
| Karte | Basiskarte (OSM Standard, CARTO Positron, OpenTopoMap, CyclOSM) | aktiv | `#setBasemap` map.js:27873; `config/basemaps.js` | Getestet: CyclOSM. Standard ist OpenTopoMap in beiden Modi. |
| Karte | Interpolation, Meeresflächen einbeziehen (Explore) | aktiv | `#setInterpolation`, `#setIncludeSea`; Landmaske map.js:18689, `/api/land_mask` | — |
| Karte | Dichte und Geschwindigkeit der Windanimation | aktiv | `#setWindDensity`, `#setAnimSpeed` | Nur in Explore sichtbar. |
| Karte | Gegenwind-Band an der Route | aktiv | map.js:11739 | — |
| Karte | „Tour Bands“ (kontinuierliche Wetterbänder entlang der Route) | im Code, aber nicht erreichbar | map.js:16353 ff.; `_tourWantBands()` gibt fest `false` zurück (map.js:17031) | Toter Code. |
| Karte | Snapshot als PNG teilen/herunterladen | aktiv | `#share` (Kartenknopf oben links), map.js:28040 (html2canvas) | Getestet: Download `WeatherMap.png`. Der Dateiname nutzt noch den alten Namen. |
| Karte | Versionsanzeige Client/Server mit Kopierknopf | aktiv | map.js:5542; `/api/frontend_version` app.py:4547 | Warnt, wenn der Server älteren Code ausführt. |
| Speichern | Tour speichern / speichern unter (`.tour`, JSON) | aktiv | `#tourProjectSaveBtn`, `#tourProjectSaveAsBtn` map.js:5332–5346, 3730 | Getestet mit simulierter File-System-Access-API: `format: touracle-tour-project`, `schemaVersion: 1`, GPX eingebettet, ca. 3,2 MB. Ohne diese API (Safari, Firefox, Nicht-localhost über HTTP) erscheint nur ein Hinweisdialog, es gibt keinen Download-Fallback. |
| Speichern | Tour öffnen (`.tour`/`.json`) | aktiv | `#tourProjectOpenBtn` map.js:5327, 3637; Fallback `#tourPlanOpenInput`; `/api/upload_gpx_text` | Getestet über den Fallback-Input. ⚠ Der Tourtitel und der vorgeschlagene Dateiname zeigen danach den internen Upload-Namen (`uploaded_1796…`) statt des Routennamens. |
| Speichern | Status „Saved/Modified“ und Dateiname | aktiv | `#tourProjectStatus`, `#tourPlanFileInfo`; `#tourPlanDirty` im Etappen-Panel | Getestet. |
| Speichern | Autosave des TourBook-Plans im Browser | aktiv | map.js:2644 (1.800 ms); localStorage `wm_tour_plan_store_v1`, `wm_active_tour_plan_id_v1`, `wm_tour_snapshot_v1` | Ein Plan pro Tour. |
| Speichern | Mehrere benannte Pläne (duplizieren, umbenennen, löschen) | entfernt | keine entsprechenden Funktionen in map.js | Ersetzt durch „ein TourBook pro Tourdatei“. |
| Speichern | Sitzung wiederherstellen (Route, Datum, Modus nach Reload) | aktiv | map.js:28068; `/api/session` app.py:5095; `project/data/session_state.json` | Getestet: Neuer Tab im selben Kontext stellt Modus, Route und Wetter wieder her. |
| Speichern | Einstellungs-Snapshot sichern/wiederherstellen | aktiv | `#settingsSave` map.js:27961, `#settingsLoad` map.js:27985 | Getestet. Einstellungen werden zusätzlich automatisch gespeichert (`touracle_settings`, map.js:14237). |
| Speichern | Live-Status-Knopf der Einstellungen | im Code, aber nicht erreichbar | `#settingsLiveStatus` in `<div hidden>`, index.html:5204 | Wird intern aktualisiert, ist aber unsichtbar. |
| Planung | Unterkunftssuche entlang der Etappenziele (Camping, Hotel, Hostel, Biwak; Radius 5–60 km) | aktiv | `#overnightSearchBtn`; `/api/overnight/discover` app.py:5121; `overnight_planner.py` | Getestet: 616 Treffer aus OpenStreetMap (Overpass, `TOURACLE_OVERPASS_ENDPOINTS`). |
| Planung | Eigene Übernachtungen (Status geplant/gebucht), Ergebnisse und Suchbereiche auf der Karte ein/aus | aktiv | map.js:1698; `#overnightShowSearchResults`, `#overnightShowSearchAreas`, `#overnightShowOwned` | Editor nicht live getestet. Intern gibt es weitere Status (`option`, `stayed`, map.js:2655), die die Oberfläche nicht anbietet. |
| Planung | Simulation alternativer Starttermine (täglich/wöchentlich, vorwärts/rückwärts) | aktiv | `#tourSlotOptimizeBtn` map.js:11323 → app.py:5249; `tour_slot_optimizer.py` | Getestet: Ergebnisfenster mit Diagramm, Zuverlässigkeitsbewertung und bestem Zeitraum. Die Referenzjahre kommen aus dem Wetter-Tab. |
| Planung | Simulationsergebnis übernehmen | aktiv | `#wmSlotApplySelected` map.js:11202 | Getestet: Startdatum 01.06. → 03.01., Wetter neu geladen. |
| Planung | Ergebnisfenster schließen/wieder öffnen, verschieben | aktiv | `#simResultsClose`, `#simResultsShowBtn` map.js:23045 | Getestet. |
| Planung | Richtungsvergleich `auto_compare` in der Simulation | im Code, aber nicht erreichbar | Backend `tour_slot_optimizer.py`; UI bietet nur `forward`/`reverse` (index.html:4864) | — |
| Planung | Analyse-Tab (Distanz, Höhenmeter, Ø Steigung, Etappenlängen, Steigungsverteilung, geladenes Wetter) | aktiv | `#tourAnalysis` map.js:22990 | Getestet. |
| Export | TourBook erstellen (Dialog mit Abschnitten und Titelfoto) | aktiv | `#tourBookCreateBtn`; Dialog map.js:4533; `frontend/tourbook/*.js`; Titelbilder `/api/cover_images/*` app.py:2565 (`cover_images.py`: Wikimedia Commons, Openverse, optional Pexels) | Getestet: 6 Abschnitte, 6 Fotovorschläge mit Lizenzangabe, PDF mit 6 Seiten. |
| Export | Ausgaben Compact / Standard / Travel Edition | aktiv | `#tbwPreset` | Getestet: Standard ohne „Travel journal“. |
| Export | Formate Hochformat / Querformat / Ride Book (eine Seite pro Fahrtag) | aktiv | `#tbwFormat` | Getestet: Umschalten. |
| Export | Integrierter PDF-Viewer (Seitenleiste, Zoom, Seitennavigation, Vollbild) | aktiv | `frontend/viewer/doc_viewer.js`; map.js:4718 | Getestet. Einmal beobachtet: Beim ersten Rendern lag ein Kartenbild von Seite 2 über Seite 1. Das heruntergeladene PDF selbst ist korrekt. |
| Export | PDF herunterladen | aktiv | `#tourPlanExportPdfBtn` | Getestet: `Montpellier,_FR_–_Bayonne,_FR.pdf` (2,4 MB). |
| Export | Drucken | aktiv | `#tourBookPrintBtn` map.js:5051 | Getestet: `window.print` wird aufgerufen. |
| Export | Teilen (Web Share API; auf macOS zusätzlich Finder/Mail) | aktiv | `#tourBookShareBtn` map.js:4807; `/api/tourbook/local_share` app.py:2622 | Getestet: Web Share mit PDF-Datei. Finder/Mail nur auf macOS bei Zugriff vom eigenen Rechner; nicht live getestet. |
| Export | Excel (XLSX) | aktiv | `#tourPlanExportExcelBtn` map.js:3786 (xlsx-js-style) | Getestet: Blatt „TourBook“, 18 Zeilen. |
| Export | CSV | aktiv | `#prefsExportTourCsv` map.js:27919 | Getestet: `tourbook.csv`. Ruhetage übernehmen Temperatur und Regen des Folgetags. |
| Export | „Open TourBook“ aus dem Etappen-Panel | aktiv | `#tourBookReadBtn` map.js:5368 | Wechselt in den TourBook-Modus. |
| Technik | Oberflächensprachen EN, DE, FR, ES, zh-CN | aktiv | `#uiLanguage`; `frontend/i18n/*.js` (je 1.045 Zeilen), `i18n.js:99` | Getestet: Deutsch. |
| Technik | Seitenleiste ein-/ausklappen und in der Breite ziehen | aktiv | `#wmSidebarToggle`, `#wmSidebarResizeHandle`; sidebar.js:327 | Getestet: Einklappen. |
| Technik | Diagnosekonsole und Statusleiste, Performance-Messung | aktiv | `#devDiagnosticsEnabled`, `#devPerformanceEnabled`; map.js:747; `diagnostics.js` | Getestet. ⚠ Die eingeschaltete Konsole verdeckt den eigenen Ausschalter in den Preferences. |
| Technik | Hilfe „How Values Are Calculated“ (je Modus) | aktiv | `#wmSectionCalcGuide` index.html:5207 | Getestet: Die Karte passt zum aktiven Modus. |
| Technik | Offline-Wetterdatenbanken (SQLite pro Jahr) | aktiv | `offline_weather_store.py`; `project/cache/offline_weather_2021…2026.sqlite` (+ `2021_wide`) | 2023–2025 ca. 1,2–1,4 GB; 2026 fast leer. Nicht im Git. |
| Technik | Offline Tile Manager (Download-Jobs, Budget/Ledger) | aktiv | `project/offline/manager_app.py`, `region_job.py`, `openmeteo_scheduler.py` | Eigenständiges Programm (Port 5003), nicht Teil der App-Oberfläche. |
| Technik | Open-Meteo-Zugriff mit Circuit Breaker (429) und Request-Ledger | aktiv | `weather_service.py:6/141/177`; `cache/openmeteo_request_ledger.sqlite` | — |
| Technik | Umgebungsvariablen | aktiv | `GPX_PATH`, `PORT`, `WM_SSL_ADHOC`, `OFFLINE_STRICT`, `OFFLINE_WEATHER_DB`, `PEXELS_API_KEY`, `TOURACLE_COVER_ALLOW_NC`, `TOURACLE_OVERPASS_ENDPOINTS`, `TOURACLE_APP_VERSION` | `WM_SSL_ADHOC` (app.py:8105) liefert HTTPS, z. B. für die Datei-Dialoge im LAN. |
| Technik | Endpunkt `/api/map` (nicht streamend) | im Code, aber nicht erreichbar | app.py:4731 | Kein Aufrufer im Frontend; ersetzt durch `/api/map_stream`. |
| Technik | Endpunkt `/api/weather_profile` | im Code, aber nicht erreichbar | app.py:3307 | Kein Aufrufer im Frontend. |
| Technik | Endpunkt `/api/strategy_map` | im Code, aber nicht erreichbar | app.py:3850 | Alias für `/api/strategic_grid`, ohne Aufrufer. |
| Technik | Endpunkt `/api/tour_slot_optimizer/progress/<id>` | im Code, aber nicht erreichbar | app.py:5449 | Das Frontend nutzt `/api/progress/<id>` (SSE) und `/result`. |
| Technik | Tabellenansicht `/table` | im Code, aber nicht erreichbar | app.py:7927 | Nur per URL, kein Link. |
| Technik | Debug-Seiten `glyphs.html`, `color_scales.html`, `/debug/<file>` | im Code, aber nicht erreichbar | `/frontend/glyphs.html`; app.py:5068 | Nur per URL. |
| Technik | Backend-Modul `glyph.py` | im Code, aber nicht erreichbar | `project/backend/glyph.py` | Wird von keinem Modul importiert; ersetzt durch `glyph_geometry.py`. |
| Technik | Windows-EXE (PyInstaller, GitHub Actions) | aktiv | `.github/workflows/build-windows-exe.yml`, `project/packaging/build_windows_exe.ps1` | Nicht ausgeführt. |
| Technik | Tests | aktiv | `project/tests/` (49 Dateien, 260 Testfunktionen) | Für diese Bestandsaufnahme nicht ausgeführt. |
| Technik | Externe Bibliotheken über CDN | aktiv | index.html:7, 5482–5485, 5880 ff. | Leaflet (unpkg/jsdelivr), html2canvas, xlsx-js-style, jsPDF, autoTable. Ohne Internet startet die Karte nicht. |

## Gefundene Mängel (Kurzliste)

1. **Demo-Route defekt:** `project/data/milano_to_rome_demo.gpx` enthält nur einen Platzhaltertext. Seit Commit `78a63deb` war die Datei nie eine echte GPX-Datei.
2. **Windgewichtung wirkungslos:** `#setWindWeighting` wird gespeichert, aber nie ausgewertet.
3. **Tourname nach „Öffnen“:** Titel und vorgeschlagener Dateiname zeigen den internen Upload-Namen.
4. **Speichern nur mit File-System-Access-API:** In Safari und Firefox oder über HTTP im LAN gibt es keinen Download-Fallback.
5. **Drei verschiedene „gutes Wetter“-Zahlen** in Profil, Wetter-Tab und PDF.
6. **Diagnosekonsole verdeckt ihren Ausschalter.**
7. **Toter oder versteckter Code:** Saison-Zeitleiste, Tour Bands, Profile-first priming, Profil-Overlay-Select, Live-Status-Knopf, fünf Endpunkte ohne Aufrufer, `glyph.py`.
8. **Hohe Zahl von `/api/stage_names`-Aufrufen** pro Ladevorgang.

## Abweichungen zur Doku

Verglichen wurden `docs/APP_DESCRIPTION.md` (Stand 2026-11-15) und `project/README.md`.

### Steht in der Doku, stimmt aber nicht mehr

| Doku-Aussage | Ist-Zustand |
|---|---|
| Drei Workflows: Tour Planning, Simulation Run, Climatic Map | Drei Modi: **Explore**, **Tour Planning**, **TourBook**. Die Simulation ist ein Tab in Tour Planning. Startmodus ist Explore. |
| Eingebaute Demo-Route Milano → Rom | Die Datei ist ein 71-Byte-Platzhalter; der Import scheitert. Die App startet ohne Route. |
| Mehrere benannte TourPlans mit Speichern, Laden, Duplizieren, Umbenennen, Löschen; Schlüssel `touracle_tour_plans_*` | Ein TourBook-Plan pro Tour. Schlüssel `wm_tour_plan_store_v1`, `wm_active_tour_plan_id_v1`, `wm_tour_snapshot_v1`. Duplizieren, Umbenennen und Löschen gibt es nicht mehr. |
| Open/Save/Save As/Import GPX als Buttons im Sidebar-Panel | Die Aktionen liegen im Menü „Tour“, dazu Export GPX. Speichern setzt die File-System-Access-API voraus (Chrome/Edge, localhost oder HTTPS). |
| PDF-Export: jsPDF-Tabelle mit autoTable, Hoch/Quer automatisch | Gestaltetes TourBook-PDF mit Titelfoto, bis zu 6 Abschnitten, 3 Ausgaben und 3 Formaten. Dazu ein integrierter Viewer, Drucken und Teilen. |
| Simulation: Richtungsmodi `forward`/`reverse`/`auto_compare`, Klimahorizont 1/3/5 Jahre, Button „Apply Selected Slot“ | Die Oberfläche bietet nur vorwärts/rückwärts und täglich/wöchentlich. Die Referenzjahre kommen aus dem Wetter-Tab. Ergebnisse erscheinen in einem verschiebbaren Fenster mit Diagramm und Zuverlässigkeitsbewertung; der Button heißt „Apply selected departure date“. |
| Climatic Map: Ebenen Temperature (Ride), Rain (Ride), Wind, Comfort | Ebenen Temperatur, Niederschlag, Wind und Keins. **Comfort gibt es nicht.** |
| Year-Range-Selector und Timescale-Slider (täglich → jährlich) | Sieben exklusive Referenzjahr-Optionen und Zeitraum-Buttons Jahr/Quartal/Monat. Die Zeitleiste ist versteckt. |
| Klimakursor: Klick zeigt Kachelstatistik | Ein Klick öffnet ein Klimaprofil des Orts mit Monatsdiagrammen und 12 Windrosen; dazu ein Hover-Tooltip. |
| Basiskarte wechselt in diesem Modus auf Carto Light | Eine Basiskarte für beide Modi, wählbar aus vier; Standard ist OpenTopoMap. |
| Profil-Legende mit wählbarem Overlay (`Temperature (°C)`, `Rain (mm)` …) | Das Profil zeigt alle Ebenen gleichzeitig; das Overlay-Select ist versteckt. |
| „Hover anywhere on the map“ für einen Orts-Tooltip | Der Tooltip erscheint beim Hover über der Route; in Explore liefert er Klimawerte. |
| Hochgeladene GPX in `project/data/uploaded_*.gpx` | Neue Uploads liegen in `project/data/sessions/<session>/uploads/`; die alten Dateien in `project/data/` werden nur noch gelesen. |
| Offline-DBs per Git LFS, Bbox Europa + Island | Die DBs liegen nur lokal (2021–2026), nicht im Git. Ein Afrika-Download läuft über den Offline Tile Manager. |
| Privacy: nur Open-Meteo/Meteostat als externe Aufrufe | Hinzu kommen OpenStreetMap/Overpass (Unterkünfte), Wikimedia Commons, Openverse und optional Pexels (Titelfotos), Kachelserver (OSM, CARTO, OpenTopoMap, CyclOSM) sowie CDNs für die JS-Bibliotheken. |
| Versionsmarker `map.js?v=151` | Version = Git-Hash plus Zeitstempel von `map.js`, über `/api/frontend_version`; im UI als Client/Server-Badge. |
| Non-Goal: keine Vorhersage über das Archiv hinaus | Ein Forecast-Modus (Open-Meteo, 14 Tage) ist vorhanden. |
| README: „Select any day-of-year“ | Es gibt keine Tagesauswahl, nur Jahr/Quartal/Monat bzw. Tourdaten. |
| README: Git LFS für `offline_weather*.sqlite` | `.gitattributes` enthält nur noch Regeln für `releases/windows/**`. |
| Tests „40+“ | 49 Testdateien mit 260 Testfunktionen. |

### Fehlt in der Doku

- Modus **TourBook** mit Arbeitsbereich: Ausgabe, Format, Inhaltsverzeichnis, Titelfoto mit Lizenzangabe, Viewer, Drucken, Teilen (inklusive macOS Finder/Mail), CSV-Export.
- **Unterkunftssuche** (Overnight-Tab) über OpenStreetMap und eigene Übernachtungen mit Status.
- **Analyse-Tab** (Steigungsverteilung, Etappenlängen).
- **Explore-Klimaprofil** (Monatsdiagramme, Windrosen) und die **Windvisualisierung**.
- **Routenfärbung nach Steigung** und das **Gegenwind-Band** an der Route.
- Tagesaktionen im Etappen-Panel: **Tag löschen**, **Notiz**.
- **Premium-Routenwetter** (Tag für Tag über Open-Meteo) und **Forecast**.
- **Lucky-Day-Kriterien** als Einstellungen.
- **Mehrsprachigkeit** (5 Sprachen).
- **Einstellungs-Snapshot**, **Diagnosekonsole**, **Versions-Badge**, **PNG-Snapshot**.
- **Offline Tile Manager** (`project/offline/`) mit Request-Budget und Ledger.
- Umgebungsvariablen `WM_SSL_ADHOC`, `OFFLINE_STRICT`, `PEXELS_API_KEY`, `TOURACLE_COVER_ALLOW_NC`, `TOURACLE_OVERPASS_ENDPOINTS`.
- Hinweis, dass die Karte ohne Internet nicht startet (Leaflet über CDN).
