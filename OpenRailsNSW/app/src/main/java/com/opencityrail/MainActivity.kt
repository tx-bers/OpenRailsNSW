package com.opencityrail

import android.app.Activity
import android.app.AlertDialog
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.graphics.Color
import android.graphics.PointF
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.util.Base64
import android.text.Editable
import android.text.TextUtils
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.SeekBar
import android.widget.ScrollView
import android.widget.TextView
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import org.json.JSONArray
import org.json.JSONObject
import org.maplibre.android.MapLibre
import org.maplibre.android.camera.CameraPosition
import org.maplibre.android.geometry.LatLng
import org.maplibre.android.maps.MapLibreMap
import org.maplibre.android.maps.MapView
import org.maplibre.android.maps.Style
import org.maplibre.android.module.http.HttpRequestUtil
import org.maplibre.android.style.expressions.Expression
import org.maplibre.android.style.layers.CircleLayer
import org.maplibre.android.style.layers.FillLayer
import org.maplibre.android.style.layers.LineLayer
import org.maplibre.android.style.layers.PropertyFactory.circleColor
import org.maplibre.android.style.layers.PropertyFactory.circleRadius
import org.maplibre.android.style.layers.PropertyFactory.circleStrokeColor
import org.maplibre.android.style.layers.PropertyFactory.circleStrokeWidth
import org.maplibre.android.style.layers.PropertyFactory.fillColor
import org.maplibre.android.style.layers.PropertyFactory.fillOpacity
import org.maplibre.android.style.layers.PropertyFactory.lineColor
import org.maplibre.android.style.layers.PropertyFactory.lineDasharray
import org.maplibre.android.style.layers.PropertyFactory.lineWidth
import org.maplibre.android.style.layers.PropertyFactory.textAllowOverlap
import org.maplibre.android.style.layers.PropertyFactory.textColor
import org.maplibre.android.style.layers.PropertyFactory.textField
import org.maplibre.android.style.layers.PropertyFactory.textHaloColor
import org.maplibre.android.style.layers.PropertyFactory.textHaloWidth
import org.maplibre.android.style.layers.PropertyFactory.textIgnorePlacement
import org.maplibre.android.style.layers.PropertyFactory.textSize
import org.maplibre.android.style.layers.SymbolLayer
import org.maplibre.android.style.sources.GeoJsonSource
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.security.SecureRandom
import java.util.concurrent.TimeUnit

private data class FavouriteTarget(
    val id: String,
    val name: String,
    val latitude: Double,
    val longitude: Double
)

class MainActivity : Activity() {

    private lateinit var mapView: MapView
    private lateinit var statusText: TextView
    private lateinit var countText: TextView
    private lateinit var vehicleList: LinearLayout
    private lateinit var listScroll: ScrollView
    private lateinit var searchInput: EditText
    private lateinit var panelToggle: TextView
    private lateinit var favoriteBanner: TextView
    private lateinit var freightToggle: TextView
    private lateinit var apiClient: OpenRailsApiClient

    private val activityScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val preferences by lazy { getSharedPreferences(PREFERENCES_NAME, MODE_PRIVATE) }
    private var mapLibreMap: MapLibreMap? = null
    private var trainSource: GeoJsonSource? = null
    private var mapReady = false
    private var screenActive = false
    private var refreshPending = false
    private var panelExpanded = true
    private var showFreightOnly = false
    private var refreshJob: Job? = null
    private var pollingJob: Job? = null
    private var latestVehicles: List<TrackedVehicle> = emptyList()
    private var maintenanceSource: GeoJsonSource? = null
    private var freightRouteSource: GeoJsonSource? = null
    private var crossingSource: GeoJsonSource? = null
    private var spotsSource: GeoJsonSource? = null
    private var stationsSource: GeoJsonSource? = null
    private var maintenanceGeoJson = EMPTY_FEATURE_COLLECTION
    private var freightRouteGeoJson = EMPTY_FEATURE_COLLECTION
    private var crossingGeoJson = EMPTY_FEATURE_COLLECTION
    private var spotsGeoJson = EMPTY_FEATURE_COLLECTION
    private var stationsGeoJson = EMPTY_FEATURE_COLLECTION
    private var activeFavoriteSets = emptySet<String>()
    private var bookmarkedTargets: List<FavouriteTarget> = emptyList()
    private val approachNotificationTimes = mutableMapOf<String, Long>()
    private var mapListenersInstalled = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.rgb(11, 17, 25)
        window.navigationBarColor = Color.rgb(11, 17, 25)

        val mapHttpClient = OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(15, TimeUnit.SECONDS)
            .callTimeout(20, TimeUnit.SECONDS)
            .addInterceptor { chain ->
                val request = chain.request().newBuilder()
                    .header("User-Agent", "OpenRailsNSW-Android/0.2.0")
                    .build()
                chain.proceed(request)
            }
            .build()
        MapLibre.getInstance(this)
        HttpRequestUtil.setOkHttpClient(mapHttpClient)
        apiClient = OpenRailsApiClient(mapHttpClient)

        buildScreen(savedInstanceState)
    }

    private fun buildScreen(savedInstanceState: Bundle?) {
        val root = FrameLayout(this).apply { setBackgroundColor(BACKGROUND) }
        mapView = MapView(this).also { it.onCreate(savedInstanceState) }
        root.addView(
            mapView,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )

        val topPanel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(12), dp(12), dp(12))
            background = roundedBackground(PANEL, 18, PANEL_BORDER)
            elevation = dp(6).toFloat()
        }
        val topRow = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
        }
        val titleColumn = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        titleColumn.addView(label("OPENRAILS NSW", 14f, TEXT_PRIMARY, true))
        statusText = label("Connecting to live trains…", 12f, TEXT_MUTED)
        statusText.maxLines = 2
        statusText.ellipsize = TextUtils.TruncateAt.END
        statusText.setPadding(0, dp(4), 0, 0)
        titleColumn.addView(statusText)
        topRow.addView(titleColumn)
        topRow.addView(actionButton("↻", "Refresh train positions") { requestRefresh() })
        topRow.addView(actionButton("☷", "Map styles and overlays") { showMapOptions() })
        topRow.addView(actionButton("⚙", "Configure data server") { showServerSettings() })
        topPanel.addView(topRow)

        favoriteBanner = label("", 12f, TEXT_PRIMARY, true).apply {
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = roundedBackground(ROW, 10, PANEL_BORDER)
            visibility = View.GONE
        }
        topPanel.addView(
            favoriteBanner,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(8) }
        )

        searchInput = EditText(this).apply {
            hint = "Search run, route or destination"
            setSingleLine(true)
            textSize = 14f
            setTextColor(TEXT_PRIMARY)
            setHintTextColor(TEXT_DIM)
            setPadding(dp(12), 0, dp(12), 0)
            background = roundedBackground(INPUT, 10, PANEL_BORDER)
            val params = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(44)
            ).apply { topMargin = dp(12) }
            layoutParams = params
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) =
                    renderVehicleList()
                override fun afterTextChanged(s: Editable?) = Unit
            })
        }
        topPanel.addView(searchInput)

        root.addView(
            topPanel,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.TOP
            ).apply {
                setMargins(dp(12), dp(12), dp(12), 0)
            }
        )

        val recenter = actionButton("⌖", "Return to Sydney") {
            mapLibreMap?.animateCamera(
                org.maplibre.android.camera.CameraUpdateFactory.newLatLngZoom(
                    LatLng(SYDNEY_LATITUDE, SYDNEY_LONGITUDE),
                    SYDNEY_ZOOM
                )
            )
        }
        root.addView(
            recenter,
            FrameLayout.LayoutParams(dp(46), dp(46), Gravity.END or Gravity.CENTER_VERTICAL)
                .apply { setMargins(0, 0, dp(12), dp(28)) }
        )

        val bottomPanel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(12), dp(14), dp(10))
            background = roundedBackground(PANEL, 18, PANEL_BORDER)
            elevation = dp(8).toFloat()
        }
        val panelHeader = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
        }
        val headingColumn = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        headingColumn.addView(label("LIVE TRAINS", 11f, TEXT_MUTED, true))
        countText = label("Waiting for data", 15f, TEXT_PRIMARY, true).also {
            it.setPadding(0, dp(3), 0, 0)
        }
        headingColumn.addView(countText)
        panelHeader.addView(headingColumn)
        freightToggle = actionButton("All", "Show all trains") {
            showFreightOnly = !showFreightOnly
            freightToggle.text = if (showFreightOnly) "Freight" else "All"
            freightToggle.contentDescription =
                if (showFreightOnly) "Show freight trains only" else "Show all trains"
            renderVehicleList()
        }
        freightToggle.layoutParams = LinearLayout.LayoutParams(dp(82), dp(42))
        panelHeader.addView(freightToggle)
        panelToggle = actionButton("⌄", "Collapse train list") { toggleVehiclePanel() }
        panelHeader.addView(panelToggle)
        bottomPanel.addView(panelHeader)

        listScroll = ScrollView(this).apply {
            isFillViewport = true
            overScrollMode = View.OVER_SCROLL_IF_CONTENT_SCROLLS
        }
        vehicleList = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, dp(8), 0, 0)
        }
        listScroll.addView(
            vehicleList,
            ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        )
        bottomPanel.addView(
            listScroll,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(205)
            )
        )

        val attribution = label("© OpenStreetMap contributors", 10f, TEXT_MUTED)
        attribution.gravity = Gravity.END
        attribution.setPadding(0, dp(6), 0, 0)
        attribution.setOnClickListener {
            startActivity(
                android.content.Intent(
                    android.content.Intent.ACTION_VIEW,
                    android.net.Uri.parse("https://www.openstreetmap.org/copyright")
                )
            )
        }
        bottomPanel.addView(attribution)
        root.addView(
            bottomPanel,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM
            ).apply {
                setMargins(dp(12), 0, dp(12), dp(12))
            }
        )

        setContentView(root)

        mapView.getMapAsync { map ->
            mapLibreMap = map
            map.cameraPosition = CameraPosition.Builder()
                .target(LatLng(SYDNEY_LATITUDE, SYDNEY_LONGITUDE))
                .zoom(SYDNEY_ZOOM)
                .build()
            loadMapStyle(map, preferences.getString(MAP_STYLE_KEY, STYLE_OSM) ?: STYLE_OSM)
        }
    }

    private fun loadMapStyle(map: MapLibreMap, styleName: String) {
        mapReady = false
        map.setStyle(Style.Builder().fromJson(mapStyleJson(styleName))) { style ->
            trainSource = GeoJsonSource(TRAIN_SOURCE_ID, toFeatureCollectionJson(latestVehicles))
            maintenanceSource = GeoJsonSource(MAINTENANCE_SOURCE_ID, maintenanceGeoJson)
            freightRouteSource = GeoJsonSource(FREIGHT_ROUTE_SOURCE_ID, freightRouteGeoJson)
            crossingSource = GeoJsonSource(CROSSING_SOURCE_ID, crossingGeoJson)
            spotsSource = GeoJsonSource(SPOTS_SOURCE_ID, spotsGeoJson)
            stationsSource = GeoJsonSource(STATIONS_SOURCE_ID, stationsGeoJson)
            style.addSource(trainSource!!)
            style.addSource(maintenanceSource!!)
            style.addSource(freightRouteSource!!)
            style.addSource(crossingSource!!)
            style.addSource(spotsSource!!)
            style.addSource(stationsSource!!)
            style.addLayer(
                FillLayer(MAINTENANCE_LAYER_ID, MAINTENANCE_SOURCE_ID).withProperties(
                    fillColor("#42E8A5"),
                    fillOpacity(0.28f)
                )
            )
            style.addLayer(
                LineLayer(FREIGHT_ROUTE_LAYER_ID, FREIGHT_ROUTE_SOURCE_ID).withProperties(
                    lineColor("#FF9F43"),
                    lineWidth(3f),
                    lineDasharray(arrayOf(2f, 2f))
                )
            )
            style.addLayer(
                CircleLayer(CROSSING_LAYER_ID, CROSSING_SOURCE_ID).withProperties(
                    circleRadius(6f),
                    circleColor("#FFD166"),
                    circleStrokeWidth(2f),
                    circleStrokeColor("#17212B")
                )
            )
            style.addLayer(
                CircleLayer(SPOTS_LAYER_ID, SPOTS_SOURCE_ID).withProperties(
                    circleRadius(7f),
                    circleColor("#55C7FF"),
                    circleStrokeWidth(2f),
                    circleStrokeColor("#102030")
                )
            )
            style.addLayer(
                CircleLayer(STATIONS_LAYER_ID, STATIONS_SOURCE_ID).withProperties(
                    circleRadius(4f),
                    circleColor("#FFFFFF"),
                    circleStrokeWidth(1.5f),
                    circleStrokeColor("#1677D2")
                )
            )
            style.addLayer(
                SymbolLayer(SPOTS_LABEL_LAYER_ID, SPOTS_SOURCE_ID).withProperties(
                    textField(Expression.get("name")),
                    textSize(10f),
                    textColor("#FFFFFF"),
                    textHaloColor("#101820"),
                    textHaloWidth(1f),
                    textAllowOverlap(true),
                    textIgnorePlacement(true)
                )
            )
            style.addLayer(
                SymbolLayer(STATIONS_LABEL_LAYER_ID, STATIONS_SOURCE_ID).withProperties(
                    textField(Expression.get("name")),
                    textSize(9f),
                    textColor("#FFFFFF"),
                    textHaloColor("#101820"),
                    textHaloWidth(1f)
                )
            )
            style.addLayer(
                CircleLayer(TRAIN_LAYER_ID, TRAIN_SOURCE_ID).withProperties(
                    circleRadius(7f),
                    circleColor(Expression.get("marker_color")),
                    circleStrokeWidth(2f),
                    circleStrokeColor("#101820")
                )
            )
            style.addLayer(
                SymbolLayer(TRAIN_LABEL_LAYER_ID, TRAIN_SOURCE_ID).withProperties(
                    textField(Expression.get("marker_label")),
                    textSize(10f),
                    textColor(Expression.get("label_color")),
                    textHaloColor("#101820"),
                    textHaloWidth(1f),
                    textAllowOverlap(true),
                    textIgnorePlacement(true)
                )
            )
            updateOverlaySources()
            mapReady = true
            statusText.text = "Map ready · loading live train positions"
            if (!mapListenersInstalled) {
                installMapListeners(map)
                mapListenersInstalled = true
            }
            loadRemoteOverlays()
            if (screenActive) startPolling()
        }
    }

    private fun installMapListeners(map: MapLibreMap) {
        map.addOnMapClickListener { latLng ->
            val point: PointF = map.projection.toScreenLocation(latLng)
            val feature = map.queryRenderedFeatures(point, TRAIN_LAYER_ID)
                .firstOrNull()
            val vehicleId = feature?.getStringProperty("vehicle_id")
            val vehicle = latestVehicles.firstOrNull { it.id == vehicleId }
            if (vehicle == null) {
                val station = map.queryRenderedFeatures(point, STATIONS_LAYER_ID).firstOrNull()
                if (station != null) {
                    showStationDetails(station.getStringProperty("station_id").orEmpty())
                    true
                } else {
                    val crossing = map.queryRenderedFeatures(point, CROSSING_LAYER_ID).firstOrNull()
                    if (crossing != null) {
                        showCrossingDetails(
                            crossing.getStringProperty("name") ?: "Level crossing",
                            latLng
                        )
                        true
                    } else {
                        val spot = map.queryRenderedFeatures(point, SPOTS_LAYER_ID).firstOrNull()
                        if (spot != null) {
                            showSpotDetails(
                                spot.getStringProperty("id").orEmpty(),
                                spot.getStringProperty("name") ?: "Railfan spot"
                            )
                            true
                        } else false
                    }
                }
            } else {
                showVehicleDetails(vehicle)
                true
            }
        }
        map.addOnMapLongClickListener { latLng ->
            showAddSpotDialog(latLng)
            true
        }
    }

    private fun mapStyleJson(styleName: String): String {
        val tiles = when (styleName) {
            STYLE_DARK -> "https://basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png"
            STYLE_LIGHT -> "https://basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png"
            else -> "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
        }
        val attribution = if (styleName == STYLE_OSM || styleName == STYLE_RAILWAY) {
            "© OpenStreetMap contributors"
        } else {
            "© OpenStreetMap contributors © CARTO"
        }
        return """
            {
              "version": 8,
              "name": "OpenRailsNSW",
              "sources": {
                "osm-raster": {
                  "type": "raster",
                  "tiles": ["$tiles"],
                  "tileSize": 256,
                  "attribution": "$attribution"
                }
              },
              "layers": [
                {"id": "osm-base", "type": "raster", "source": "osm-raster", "minzoom": 0, "maxzoom": 19}
              ]
            }
        """.trimIndent()
    }

    private fun showMapOptions() {
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(6), dp(20), 0)
        }
        container.addView(label("Map style", 13f, TEXT_MUTED, true))
        val styles = listOf(
            STYLE_OSM to "OSM Standard",
            STYLE_LIGHT to "Light",
            STYLE_DARK to "Dark",
            STYLE_RAILWAY to "Railway infrastructure"
        )
        val radioGroup = RadioGroup(this).apply { orientation = RadioGroup.VERTICAL }
        styles.forEach { (value, title) ->
            val radio = RadioButton(this).apply {
                id = View.generateViewId()
                text = title
                tag = value
                setTextColor(TEXT_PRIMARY)
                isChecked = preferences.getString(MAP_STYLE_KEY, STYLE_OSM) == value
            }
            radioGroup.addView(radio)
        }
        radioGroup.setOnCheckedChangeListener { group, checkedId ->
            val selected = group.findViewById<RadioButton>(checkedId)?.tag as? String ?: STYLE_OSM
            preferences.edit().putString(MAP_STYLE_KEY, selected).apply()
            mapLibreMap?.let { loadMapStyle(it, selected) }
        }
        container.addView(radioGroup)
        container.addView(label("Infrastructure overlays", 13f, TEXT_MUTED, true).apply {
            setPadding(0, dp(8), 0, dp(2))
        })
        listOf(
            OVERLAY_DEPOTS to "Maintenance centres and depots",
            OVERLAY_FREIGHT to "Predicted freight route",
            OVERLAY_CROSSINGS to "Level crossings",
            OVERLAY_SPOTS to "Railfan spots",
            OVERLAY_STATIONS to "Station markers and info"
        ).forEach { (key, title) ->
            val check = android.widget.CheckBox(this).apply {
                text = title
                setTextColor(TEXT_PRIMARY)
                isChecked = preferences.getBoolean(key, true)
                setOnCheckedChangeListener { _, checked ->
                    preferences.edit().putBoolean(key, checked).apply()
                    updateOverlaySources()
                }
            }
            container.addView(check)
        }
        AlertDialog.Builder(this)
            .setTitle("Map layers")
            .setView(container)
            .setPositiveButton("Done", null)
            .show()
    }

    private fun loadRemoteOverlays() {
        val baseUrl = preferences.getString(API_BASE_URL_KEY, BuildConfig.OPENRAILS_API_BASE_URL)
            ?: BuildConfig.OPENRAILS_API_BASE_URL
        activityScope.launch {
            try {
                val corridors = apiClient.getJson(baseUrl, "corridors")
                val features = corridors.optJSONArray("features") ?: JSONArray()
                val depots = JSONArray()
                val freight = JSONArray()
                val crossings = JSONArray()
                for (index in 0 until features.length()) {
                    val feature = features.optJSONObject(index) ?: continue
                    when (feature.optJSONObject("properties")?.optString("kind")) {
                        "maintenance_centre" -> depots.put(feature)
                        "predicted_freight_route" -> freight.put(feature)
                        "level_crossing" -> crossings.put(feature)
                    }
                }
                maintenanceGeoJson = featureCollection(depots)
                freightRouteGeoJson = featureCollection(freight)
                crossingGeoJson = featureCollection(crossings)
                val spots = apiClient.getJson(baseUrl, "spots")
                    .optJSONArray("spots") ?: JSONArray()
                val spotBookmarks = preferences.getString(BOOKMARKED_SPOTS_KEY, "")
                    .orEmpty().split(',').map { it.trim() }.filter { it.isNotBlank() }.toSet()
                val bookmarked = mutableListOf<FavouriteTarget>()
                for (i in 0 until spots.length()) {
                    val spot = spots.optJSONObject(i) ?: continue
                    val id = spot.optString("id")
                    val latitude = spot.optDouble("latitude", Double.NaN)
                    val longitude = spot.optDouble("longitude", Double.NaN)
                    if (id in spotBookmarks && latitude.isFinite() && longitude.isFinite()) {
                        bookmarked.add(
                            FavouriteTarget(id, spot.optString("name"), latitude, longitude)
                        )
                    }
                }
                val syncedSpots = try {
                    JSONArray(preferences.getString(SYNCED_SPOTS_KEY, "[]") ?: "[]")
                } catch (_: Exception) {
                    JSONArray()
                }
                for (i in 0 until syncedSpots.length()) {
                    val synced = syncedSpots.optJSONObject(i) ?: continue
                    val id = synced.optString("id")
                    val latitude = synced.optDouble("latitude", Double.NaN)
                    val longitude = synced.optDouble("longitude", Double.NaN)
                    if (id in spotBookmarks && latitude.isFinite() && longitude.isFinite() &&
                        bookmarked.none { it.id == id }
                    ) {
                        bookmarked.add(
                            FavouriteTarget(id, synced.optString("name"), latitude, longitude)
                        )
                    }
                    if ((0 until spots.length()).none {
                            spots.optJSONObject(it)?.optString("name") == synced.optString("name")
                        }) {
                        spots.put(synced)
                    }
                }
                spotsGeoJson = spotsToGeoJson(spots)
                try {
                    val stations = apiClient.getJson(baseUrl, "stations")
                        .optJSONArray("stations") ?: JSONArray()
                    stationsGeoJson = stationsToGeoJson(stations)
                    val stationBookmarks = preferences.getString(BOOKMARKED_STATIONS_KEY, "")
                        .orEmpty().split(',').map { it.trim() }.filter { it.isNotBlank() }.toSet()
                    for (i in 0 until stations.length()) {
                        val station = stations.optJSONObject(i) ?: continue
                        val id = station.optString("id")
                        val latitude = station.optDouble("latitude", Double.NaN)
                        val longitude = station.optDouble("longitude", Double.NaN)
                        if (id in stationBookmarks && latitude.isFinite() && longitude.isFinite()) {
                            bookmarked.add(
                                FavouriteTarget(id, station.optString("name"), latitude, longitude)
                            )
                        }
                    }
                } catch (exception: Exception) {
                    stationsGeoJson = EMPTY_FEATURE_COLLECTION
                    if (screenActive) {
                        statusText.text =
                            "Station markers unavailable · ${exception.message ?: "server error"}"
                    }
                }
                bookmarkedTargets = bookmarked
                updateOverlaySources()
            } catch (exception: Exception) {
                if (screenActive) {
                    statusText.text = "Map overlays unavailable · ${exception.message ?: "server error"}"
                }
            }
        }
    }

    private fun featureCollection(features: JSONArray): String =
        JSONObject().put("type", "FeatureCollection").put("features", features).toString()

    private fun spotsToGeoJson(spots: JSONArray): String {
        val features = JSONArray()
        for (index in 0 until spots.length()) {
            val spot = spots.optJSONObject(index) ?: continue
            val latitude = spot.optDouble("latitude", Double.NaN)
            val longitude = spot.optDouble("longitude", Double.NaN)
            if (!latitude.isFinite() || !longitude.isFinite()) continue
            features.put(
                JSONObject()
                    .put("type", "Feature")
                    .put("geometry", JSONObject().put("type", "Point")
                        .put("coordinates", JSONArray().put(longitude).put(latitude)))
                    .put("properties", JSONObject()
                        .put("id", spot.optString("id"))
                        .put("name", spot.optString("name"))
                        .put("notes", spot.optString("notes"))
                        .put("direction", spot.optString("direction"))
                        .put("photo_url", spot.optString("photo_url")))
            )
        }
        return featureCollection(features)
    }

    private fun stationsToGeoJson(stations: JSONArray): String {
        val features = JSONArray()
        for (index in 0 until stations.length()) {
            val station = stations.optJSONObject(index) ?: continue
            val latitude = station.optDouble("latitude", Double.NaN)
            val longitude = station.optDouble("longitude", Double.NaN)
            if (!latitude.isFinite() || !longitude.isFinite()) continue
            features.put(
                JSONObject()
                    .put("type", "Feature")
                    .put("geometry", JSONObject().put("type", "Point")
                        .put("coordinates", JSONArray().put(longitude).put(latitude)))
                    .put("properties", JSONObject()
                        .put("station_id", station.optString("id"))
                        .put("name", station.optString("name")))
            )
        }
        return featureCollection(features)
    }

    private fun updateOverlaySources() {
        maintenanceSource?.setGeoJson(
            if (preferences.getBoolean(OVERLAY_DEPOTS, true)) maintenanceGeoJson
            else EMPTY_FEATURE_COLLECTION
        )
        freightRouteSource?.setGeoJson(
            if (preferences.getBoolean(OVERLAY_FREIGHT, true)) freightRouteGeoJson
            else EMPTY_FEATURE_COLLECTION
        )
        crossingSource?.setGeoJson(
            if (preferences.getBoolean(OVERLAY_CROSSINGS, true)) crossingGeoJson
            else EMPTY_FEATURE_COLLECTION
        )
        spotsSource?.setGeoJson(
            if (preferences.getBoolean(OVERLAY_SPOTS, true)) spotsGeoJson
            else EMPTY_FEATURE_COLLECTION
        )
        stationsSource?.setGeoJson(
            if (preferences.getBoolean(OVERLAY_STATIONS, false)) stationsGeoJson
            else EMPTY_FEATURE_COLLECTION
        )
    }

    private fun showAddSpotDialog(latLng: LatLng) {
        val name = EditText(this).apply { hint = "Spot name" }
        val notes = EditText(this).apply { hint = "Notes (optional)" }
        val direction = EditText(this).apply { hint = "Viewing direction (optional)" }
        val photo = EditText(this).apply {
            hint = "Photo URL (HTTPS, optional)"
            inputType = android.text.InputType.TYPE_TEXT_VARIATION_URI
        }
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(4), dp(22), 0)
            addView(name)
            addView(notes)
            addView(direction)
            addView(photo)
        }
        AlertDialog.Builder(this)
            .setTitle("Add railfan spot")
            .setMessage("Coordinates: %.5f, %.5f".format(latLng.latitude, latLng.longitude))
            .setView(form)
            .setPositiveButton("Save") { _, _ ->
                val baseUrl = preferences.getString(API_BASE_URL_KEY, BuildConfig.OPENRAILS_API_BASE_URL)
                    ?: BuildConfig.OPENRAILS_API_BASE_URL
                activityScope.launch {
                    try {
                        apiClient.postJson(
                            baseUrl,
                            "spots",
                            JSONObject()
                                .put("name", name.text.toString())
                                .put("latitude", latLng.latitude)
                                .put("longitude", latLng.longitude)
                                .put("notes", notes.text.toString())
                                .put("direction", direction.text.toString())
                                .put("photo_url", photo.text.toString())
                        )
                        loadRemoteOverlays()
                        android.widget.Toast.makeText(
                            this@MainActivity, "Spot saved", android.widget.Toast.LENGTH_SHORT
                        ).show()
                    } catch (exception: Exception) {
                        android.widget.Toast.makeText(
                            this@MainActivity,
                            "Could not save spot: ${exception.message}",
                            android.widget.Toast.LENGTH_LONG
                        ).show()
                    }
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun showSpotDetails(spotId: String, name: String) {
        val bookmarks = preferences.getString(BOOKMARKED_SPOTS_KEY, "")
            .orEmpty().split(',').map { it.trim() }.filter { it.isNotBlank() }.toMutableSet()
        val isBookmarked = spotId.isNotBlank() && spotId in bookmarks
        AlertDialog.Builder(this)
            .setTitle(name)
            .setMessage("Community railfan viewpoint")
            .setPositiveButton(if (isBookmarked) "Remove bookmark" else "Bookmark") { _, _ ->
                if (spotId.isNotBlank()) {
                    if (isBookmarked) bookmarks.remove(spotId) else bookmarks.add(spotId)
                    preferences.edit()
                        .putString(BOOKMARKED_SPOTS_KEY, bookmarks.joinToString(","))
                        .apply()
                    loadRemoteOverlays()
                }
            }
            .setNegativeButton("Close", null)
            .show()
    }

    private fun showStationDetails(stationId: String) {
        if (stationId.isBlank()) return
        val baseUrl = preferences.getString(API_BASE_URL_KEY, BuildConfig.OPENRAILS_API_BASE_URL)
            ?: BuildConfig.OPENRAILS_API_BASE_URL
        activityScope.launch {
            try {
                val response = apiClient.getJson(baseUrl, "stations/${Uri.encode(stationId)}")
                val station = response.optJSONObject("station") ?: JSONObject()
                val arrivals = response.optJSONArray("arrivals") ?: JSONArray()
                val trackwork = response.optJSONArray("trackwork") ?: JSONArray()
                val lines = response.optJSONArray("lines") ?: JSONArray()
                val amenities = station.optJSONObject("amenities") ?: JSONObject()
                val bookmarks = preferences.getString(BOOKMARKED_STATIONS_KEY, "")
                    .orEmpty().split(',').map { it.trim() }.filter { it.isNotBlank() }.toMutableSet()
                val isBookmarked = stationId in bookmarks
                val details = buildString {
                    append("Accessibility: ")
                    append(
                        when {
                            station.isNull("accessible") -> "Unknown"
                            station.optBoolean("accessible") -> "Wheelchair accessible"
                            else -> "Not listed as wheelchair accessible"
                        }
                    )
                    append("\nLines: ")
                    append((0 until lines.length()).mapNotNull {
                        lines.optJSONObject(it)?.optString("short_name")
                    }.joinToString(", ").ifBlank { "Unavailable" })
                    if (amenities.length() > 0) {
                        append("\nAmenities: ")
                        append(amenities.keys().asSequence().joinToString(", ") { key ->
                            "$key: ${amenities.opt(key)}"
                        })
                    }
                    append("\n\nUpcoming trains:")
                    for (i in 0 until minOf(arrivals.length(), 5)) {
                        val arrival = arrivals.optJSONObject(i) ?: continue
                        append("\n${arrival.optString("route_name")} → ${arrival.optString("destination")}")
                        arrival.optString("platform").takeIf { it.isNotBlank() }?.let {
                            append(" · Platform $it")
                        }
                        append(" · ${arrival.optInt("due_seconds")}s")
                    }
                    if (arrivals.length() == 0) append("\nNo arrival data available.")
                    append("\n\nTrackwork alerts: ")
                    append(trackwork.length())
                    for (i in 0 until minOf(trackwork.length(), 3)) {
                        append("\n• ${trackwork.optJSONObject(i)?.optString("header")}")
                    }
                }
                AlertDialog.Builder(this@MainActivity)
                    .setTitle(station.optString("name", stationId))
                    .setMessage(details)
                    .setPositiveButton(if (isBookmarked) "Remove bookmark" else "Bookmark") { _, _ ->
                        if (isBookmarked) bookmarks.remove(stationId) else bookmarks.add(stationId)
                        preferences.edit()
                            .putString(BOOKMARKED_STATIONS_KEY, bookmarks.joinToString(","))
                            .apply()
                        loadRemoteOverlays()
                    }
                    .setNegativeButton("Close", null)
                    .show()
            } catch (exception: Exception) {
                android.widget.Toast.makeText(
                    this@MainActivity,
                    "Station details unavailable: ${exception.message}",
                    android.widget.Toast.LENGTH_LONG
                ).show()
            }
        }
    }

    private fun showCrossingDetails(name: String, location: LatLng) {
        val nearest = latestVehicles.minByOrNull {
            haversineMetres(location.latitude, location.longitude, it.latitude, it.longitude)
        }
        val estimate = nearest?.let { vehicle ->
            val distance = haversineMetres(
                location.latitude, location.longitude, vehicle.latitude, vehicle.longitude
            )
            val speed = (vehicle.speedKmh ?: 30.0).coerceAtLeast(5.0) / 3.6
            val eta = (distance / speed).toInt()
            "${vehicle.runNumber.ifBlank { vehicle.routeName }} · about ${eta / 60}m ${eta % 60}s"
        } ?: "No nearby live train to estimate."
        AlertDialog.Builder(this)
            .setTitle(name)
            .setMessage("Next pass estimate: $estimate\nApproximate only; direction and track may be unavailable.")
            .setPositiveButton("Close", null)
            .show()
    }

    private fun haversineMetres(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
        val earthRadius = 6_371_000.0
        val phi1 = Math.toRadians(lat1)
        val phi2 = Math.toRadians(lat2)
        val deltaPhi = Math.toRadians(lat2 - lat1)
        val deltaLambda = Math.toRadians(lon2 - lon1)
        val value = kotlin.math.sin(deltaPhi / 2).let { it * it } +
            kotlin.math.cos(phi1) * kotlin.math.cos(phi2) *
            kotlin.math.sin(deltaLambda / 2).let { it * it }
        return earthRadius * 2 * kotlin.math.atan2(
            kotlin.math.sqrt(value), kotlin.math.sqrt(1 - value)
        )
    }

    private fun requestRefresh() {
        if (!screenActive || !mapReady) return
        if (refreshJob?.isActive == true) {
            refreshPending = true
            return
        }

        refreshJob = activityScope.launch {
            do {
                refreshPending = false
                statusText.text = "Updating live train positions…"
                val baseUrl = preferences.getString(API_BASE_URL_KEY, BuildConfig.OPENRAILS_API_BASE_URL)
                    ?: BuildConfig.OPENRAILS_API_BASE_URL
                try {
                    val feed = apiClient.fetchVehicles(baseUrl)
                    if (!screenActive || isFinishing || isDestroyed) return@launch
                    latestVehicles = feed.vehicles
                    trainSource?.setGeoJson(toFeatureCollectionJson(feed.vehicles))
                    val time = feed.updatedAt?.substringAfter('T')?.take(8)
                        ?: SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
                    val status = when (feed.status) {
                        "live" -> "LIVE"
                        "demo" -> "DEMO"
                        else -> feed.status.uppercase(Locale.getDefault())
                    }
                    val source = feed.activeSource?.substringAfterLast(':')
                        ?.replace('-', ' ')
                        ?.takeIf { it.isNotBlank() }
                    statusText.text = "$status${source?.let { " · $it" } ?: ""} · updated $time"
                    if (feed.message.isNotBlank() && feed.status != "live") {
                        statusText.text = "$status · ${feed.message}"
                    }
                    countText.text = "${feed.vehicles.size} ${if (feed.vehicles.size == 1) "train" else "trains"}"
                    renderVehicleList()
                    updateFavoriteBanner(feed.vehicles)
                } catch (exception: CancellationException) {
                    throw exception
                } catch (exception: Exception) {
                    if (!screenActive || isFinishing || isDestroyed) return@launch
                    val error = exception.message ?: "Check your connection and server address."
                    statusText.text = "Unable to load trains · $error"
                    if (latestVehicles.isEmpty()) {
                        countText.text = "No train positions"
                        renderEmptyMessage("Could not load live data. Tap ↻ to retry or ⚙ to change the server.")
                    }
                }
            }
            while (refreshPending && screenActive)
        }
    }

    private fun startPolling() {
        if (!screenActive || !mapReady || pollingJob?.isActive == true) return
        pollingJob = activityScope.launch {
            while (isActive) {
                requestRefresh()
                refreshJob?.join()
                delay(REFRESH_INTERVAL_MS)
            }
        }
    }

    private fun renderVehicleList() {
        if (!::vehicleList.isInitialized) return
        vehicleList.removeAllViews()
        val query = searchInput.text?.toString()?.trim()?.lowercase(Locale.getDefault()).orEmpty()
        val visible = latestVehicles.filter { vehicle ->
            (!showFreightOnly || vehicle.isFreight) &&
                (query.isBlank() || listOf(
                vehicle.id,
                vehicle.runNumber,
                vehicle.routeName,
                vehicle.routeId,
                vehicle.destination,
                vehicle.stopName,
                vehicle.setName,
                vehicle.category.orEmpty(),
                if (vehicle.isFreight) "freight" else "passenger"
            ).any { it.lowercase(Locale.getDefault()).contains(query) })
        }

        if (visible.isEmpty()) {
            val message = if (latestVehicles.isEmpty()) {
                "Train positions will appear here when the feed is available."
            } else {
                "No trains match “$query”."
            }
            renderEmptyMessage(message)
            return
        }

        visible.take(MAX_VISIBLE_LIST_ITEMS).forEach { vehicle ->
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(10), dp(9), dp(10), dp(9))
                background = roundedBackground(ROW, 11, ROW_BORDER)
                isClickable = true
                isFocusable = true
                setOnClickListener {
                    mapLibreMap?.animateCamera(
                        org.maplibre.android.camera.CameraUpdateFactory.newLatLngZoom(
                            LatLng(vehicle.latitude, vehicle.longitude),
                            14.0
                        )
                    )
                    showVehicleDetails(vehicle)
                }
            }
            val colorStripe = View(this).apply {
                background = roundedBackground(
                    if (vehicle.isFreight) FREIGHT_COLOR else Color.parseColor(vehicle.routeColor),
                    3
                )
            }
            row.addView(
                colorStripe,
                LinearLayout.LayoutParams(dp(4), dp(38)).apply { rightMargin = dp(10) }
            )
            val textColumn = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            }
            val serviceTitle = buildString {
                if (vehicle.runNumber.isNotBlank()) append("${vehicle.runNumber} · ")
                append(vehicle.routeName)
                if (vehicle.destination.isNotBlank()) append(" → ${vehicle.destination}")
            }
            textColumn.addView(label(serviceTitle, 13f, TEXT_PRIMARY, true))
            val metadata = listOfNotNull(
                vehicle.setName.takeIf { it.isNotBlank() },
                vehicle.stopName.takeIf { it.isNotBlank() }?.let { "Near $it" },
                vehicle.speedKmh?.let { "${it.toInt()} km/h" },
                vehicle.staleSeconds?.takeIf { vehicle.stale }?.let { "stale ${it}s" },
                vehicle.ageSeconds?.let { "${it}s ago" },
                "Freight".takeIf { vehicle.isFreight }
            ).joinToString(" · ")
            textColumn.addView(
                label(metadata.ifBlank { "Tap for live service details" }, 11f, TEXT_MUTED)
            )
            row.addView(textColumn)
            vehicleList.addView(
                row,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                ).apply { bottomMargin = dp(6) }
            )
        }
        if (visible.size > MAX_VISIBLE_LIST_ITEMS) {
            vehicleList.addView(
                label("Showing first $MAX_VISIBLE_LIST_ITEMS trains · search to narrow results", 11f, TEXT_MUTED).apply {
                    setPadding(dp(4), dp(4), dp(4), dp(8))
                }
            )
        }
    }

    private fun renderEmptyMessage(message: String) {
        vehicleList.removeAllViews()
        vehicleList.addView(
            label(message, 12f, TEXT_MUTED).apply {
                setPadding(dp(3), dp(12), dp(3), dp(16))
            }
        )
    }

    private fun toggleVehiclePanel() {
        panelExpanded = !panelExpanded
        listScroll.visibility = if (panelExpanded) View.VISIBLE else View.GONE
        searchInput.visibility = if (panelExpanded) View.VISIBLE else View.GONE
        panelToggle.text = if (panelExpanded) "⌄" else "⌃"
        panelToggle.contentDescription = if (panelExpanded) "Collapse train list" else "Expand train list"
    }

    private fun showVehicleDetails(vehicle: TrackedVehicle) {
        val speed = vehicle.speedKmh?.let { "%.0f km/h".format(Locale.getDefault(), it) }
            ?: "Unavailable"
        val bearing = vehicle.bearing?.let { bearingDirection(it) } ?: "Unavailable"
        val details = buildString {
            append(vehicle.routeName)
            append(" → ")
            append(vehicle.destination)
            append("\n\n")
            append("Run number: ${vehicle.runNumber.ifBlank { "—" }}\n")
            append("Vehicle: ${vehicle.id.ifBlank { "—" }}\n")
            append("Train class: ${vehicle.vehicleClass.ifBlank { "Unknown" }}\n")
            append("Set: ${vehicle.setName.ifBlank { "Unknown" }}\n")
            append("Current stop: ${vehicle.stopName.ifBlank { "Unavailable" }}\n")
            append("Category: ${if (vehicle.isFreight) "Freight" else vehicle.category ?: "Passenger"}\n")
            append("Speed: $speed${vehicle.speedSource?.let { " ($it)" } ?: ""}\n")
            append("Direction: $bearing\n")
            append("Last update: ${vehicle.ageSeconds?.let { "$it seconds ago" } ?: "Unknown"}")
            if (vehicle.stale) {
                append("\nTracking timed out after ${vehicle.staleSeconds ?: vehicle.ageSeconds ?: 0}s")
                append("\nReason: ${vehicle.timeoutReason ?: "No recent telemetry"}")
            }
            if (vehicle.locationApproximate) append("\nLocation is approximate (fallback source).")
            if (vehicle.predictedPasses.isNotEmpty()) {
                append("\n\nPredicted passes:")
                vehicle.predictedPasses.take(5).forEach { pass ->
                    val clock = pass.predictedAt?.substringAfter('T')?.take(8) ?: "time unknown"
                    append("\n• ${pass.name} · $clock")
                    pass.platform?.let { append(" · Platform $it") }
                    pass.passingSide?.let { append(" · $it") }
                }
            }
        }
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(6), dp(22), dp(4))
        }
        content.addView(label(details, 14f, TEXT_PRIMARY))
        val playbackLabel = label("7-day position playback · loading…", 12f, TEXT_MUTED).apply {
            setPadding(0, dp(14), 0, dp(2))
        }
        val playback = SeekBar(this).apply {
            isEnabled = false
            max = 0
        }
        content.addView(playbackLabel)
        content.addView(playback)
        val dialog = AlertDialog.Builder(this)
            .setTitle(vehicle.runNumber.ifBlank { vehicle.routeName })
            .setView(content)
            .setPositiveButton("Close", null)
            .create()
        dialog.show()
        val run = vehicle.runNumber.ifBlank { vehicle.tripId }
        if (run.isBlank()) {
            playbackLabel.text = "No run identifier for playback."
            return
        }
        val baseUrl = preferences.getString(API_BASE_URL_KEY, BuildConfig.OPENRAILS_API_BASE_URL)
            ?: BuildConfig.OPENRAILS_API_BASE_URL
        activityScope.launch {
            try {
                val response = apiClient.getJson(baseUrl, "history/train/${Uri.encode(run)}")
                val points = response.optJSONArray("points") ?: JSONArray()
                if (points.length() == 0) {
                    playbackLabel.text = "No saved positions for this run yet."
                    return@launch
                }
                playback.max = points.length() - 1
                playback.isEnabled = points.length() > 1
                playbackLabel.text = "Position history · ${points.length()} saved points"
                playback.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                    override fun onProgressChanged(seekBar: SeekBar?, progress: Int, fromUser: Boolean) {
                        val point = points.optJSONObject(progress) ?: return
                        val latitude = point.optDouble("latitude", Double.NaN)
                        val longitude = point.optDouble("longitude", Double.NaN)
                        if (!latitude.isFinite() || !longitude.isFinite()) return
                        mapLibreMap?.animateCamera(
                            org.maplibre.android.camera.CameraUpdateFactory.newLatLngZoom(
                                LatLng(latitude, longitude), 14.0
                            )
                        )
                        val at = point.optLong("history_at", 0L)
                        playbackLabel.text = if (at > 0) {
                            "Position history · ${Date(at * 1000).toString()}"
                        } else {
                            "Position history · point ${progress + 1}"
                        }
                    }
                    override fun onStartTrackingTouch(seekBar: SeekBar?) = Unit
                    override fun onStopTrackingTouch(seekBar: SeekBar?) = Unit
                })
            } catch (exception: Exception) {
                playbackLabel.text = "Playback unavailable · ${exception.message ?: "server error"}"
            }
        }
    }

    private fun showServerSettings() {
        val serverInput = EditText(this).apply {
            setSingleLine(true)
            setText(preferences.getString(API_BASE_URL_KEY, BuildConfig.OPENRAILS_API_BASE_URL))
            hint = "https://your-openrails-server.example"
            textSize = 14f
            setPadding(dp(12), dp(10), dp(12), dp(10))
            background = roundedBackground(INPUT, 10, PANEL_BORDER)
        }
        val favoritesButton = actionButton("Choose favourite sets", "Choose favourite train sets") {
            showFavoriteSetPicker()
        }.apply {
            text = "Choose favourite sets"
            textSize = 14f
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(44)
            ).apply { topMargin = dp(8) }
        }
        val syncTokenInput = EditText(this).apply {
            setSingleLine(true)
            setText(preferences.getString(SYNC_TOKEN_KEY, ""))
            hint = "Private sync token (optional)"
            textSize = 14f
            setPadding(dp(12), dp(10), dp(12), dp(10))
            background = roundedBackground(INPUT, 10, PANEL_BORDER)
        }
        val generateToken = actionButton("Generate private sync token", "Generate a random cloud sync token") {
            syncTokenInput.setText(generateSyncToken())
        }.apply {
            text = "Generate private sync token"
            textSize = 14f
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(44)
            ).apply { topMargin = dp(6) }
        }
        val stationBookmarks = EditText(this).apply {
            setSingleLine(true)
            setText(preferences.getString(BOOKMARKED_STATIONS_KEY, ""))
            hint = "Bookmarked station IDs, comma separated"
            textSize = 14f
            setPadding(dp(12), dp(10), dp(12), dp(10))
            background = roundedBackground(INPUT, 10, PANEL_BORDER)
        }
        val spotBookmarks = EditText(this).apply {
            setSingleLine(true)
            setText(preferences.getString(BOOKMARKED_SPOTS_KEY, ""))
            hint = "Bookmarked spot IDs, comma separated"
            textSize = 14f
            setPadding(dp(12), dp(10), dp(12), dp(10))
            background = roundedBackground(INPUT, 10, PANEL_BORDER)
        }
        val notifications = android.widget.CheckBox(this).apply {
            text = "Notify when a favourite set appears"
            setTextColor(TEXT_PRIMARY)
            isChecked = preferences.getBoolean(NOTIFICATIONS_KEY, false)
        }
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(4), dp(22), 0)
            addView(serverInput)
            addView(favoritesButton)
            addView(notifications)
            addView(label("Cloud sync token", 12f, TEXT_MUTED, true).apply {
                setPadding(0, dp(12), 0, dp(4))
            })
            addView(syncTokenInput)
            addView(generateToken)
            addView(stationBookmarks)
            addView(spotBookmarks)
            addView(
                label("Use the same random token on each device. It is a bearer secret; keep it private.", 12f, TEXT_MUTED).apply {
                    setPadding(0, dp(8), 0, 0)
                }
            )
            addView(actionButton("Sync now", "Sync favourites, spots, and map theme") {
                val token = syncTokenInput.text.toString().trim()
                if (token.length < 32) {
                    syncTokenInput.error = "Generate a token of at least 32 characters."
                } else {
                    preferences.edit().putString(SYNC_TOKEN_KEY, token).apply()
                    performCloudSync(token)
                }
            }.apply {
                text = "Sync now"
                textSize = 14f
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, dp(44)
                ).apply { topMargin = dp(8) }
            })
        }
        val dialog = AlertDialog.Builder(this)
            .setTitle("Data server")
            .setView(container)
            .setPositiveButton("Save", null)
            .setNeutralButton("Use default") { _, _ ->
                preferences.edit().remove(API_BASE_URL_KEY).apply()
                latestVehicles = emptyList()
                renderVehicleList()
                requestRefresh()
            }
            .setNegativeButton("Cancel", null)
            .create()
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val url = serverInput.text.toString().trim().trimEnd('/')
                val parsed = Uri.parse(url)
                if (!parsed.scheme.equals("https", ignoreCase = true) || parsed.host.isNullOrBlank()) {
                    serverInput.error = "Enter a valid HTTPS server address."
                    return@setOnClickListener
                }
                preferences.edit()
                    .putString(API_BASE_URL_KEY, url)
                    .putString(SYNC_TOKEN_KEY, syncTokenInput.text.toString().trim())
                    .putString(BOOKMARKED_STATIONS_KEY, stationBookmarks.text.toString().trim())
                    .putString(BOOKMARKED_SPOTS_KEY, spotBookmarks.text.toString().trim())
                    .putBoolean(NOTIFICATIONS_KEY, notifications.isChecked)
                    .apply()
                loadRemoteOverlays()
                if (notifications.isChecked && Build.VERSION.SDK_INT >= 33 &&
                    checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) !=
                    android.content.pm.PackageManager.PERMISSION_GRANTED
                ) {
                    requestPermissions(
                        arrayOf(android.Manifest.permission.POST_NOTIFICATIONS),
                        NOTIFICATION_PERMISSION_REQUEST
                    )
                }
                latestVehicles = emptyList()
                renderVehicleList()
                statusText.text = "Connecting to $url"
                requestRefresh()
                dialog.dismiss()
            }
        }
        dialog.show()
    }

    private fun showFavoriteSetPicker() {
        val options = arrayOf(
            "XPT", "Xplorer", "V set", "Waratah", "Mariyung", "Oscar",
            "Tangara", "Endeavour", "Hunter", "Freight"
        )
        val selected = preferences.getStringSet(FAVORITE_SETS_KEY, emptySet())
            ?.toMutableSet() ?: mutableSetOf()
        val checked = BooleanArray(options.size) { options[it] in selected }
        AlertDialog.Builder(this)
            .setTitle("Favourite train sets")
            .setMultiChoiceItems(options, checked) { _, which, isChecked ->
                if (isChecked) selected.add(options[which]) else selected.remove(options[which])
            }
            .setPositiveButton("Save") { _, _ ->
                preferences.edit().putStringSet(FAVORITE_SETS_KEY, selected).apply()
                updateFavoriteBanner(latestVehicles)
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun generateSyncToken(): String {
        val bytes = ByteArray(32)
        SecureRandom().nextBytes(bytes)
        return Base64.encodeToString(
            bytes,
            Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING
        )
    }

    private fun performCloudSync(token: String) {
        val baseUrl = preferences.getString(API_BASE_URL_KEY, BuildConfig.OPENRAILS_API_BASE_URL)
            ?: BuildConfig.OPENRAILS_API_BASE_URL
        activityScope.launch {
            try {
                val currentSets = preferences.getStringSet(FAVORITE_SETS_KEY, emptySet())
                    ?.toMutableSet() ?: mutableSetOf()
                val currentStations = preferences.getString(BOOKMARKED_STATIONS_KEY, "")
                    .orEmpty().split(',').map { it.trim() }.filter { it.isNotBlank() }.toMutableSet()
                val currentSpotBookmarks = preferences.getString(BOOKMARKED_SPOTS_KEY, "")
                    .orEmpty().split(',').map { it.trim() }.filter { it.isNotBlank() }.toMutableSet()
                var syncedSpots = JSONArray()
                var cloudTheme = JSONObject()
                try {
                    val cloud = apiClient.getJson(baseUrl, "sync", token)
                    val data = cloud.optJSONObject("data") ?: JSONObject()
                    data.optJSONArray("favourite_sets")?.let { values ->
                        for (i in 0 until values.length()) currentSets.add(values.optString(i))
                    }
                    data.optJSONArray("bookmarked_stations")?.let { values ->
                        for (i in 0 until values.length()) currentStations.add(values.optString(i))
                    }
                    data.optJSONArray("bookmarked_spots")?.let { values ->
                        for (i in 0 until values.length()) currentSpotBookmarks.add(values.optString(i))
                    }
                    syncedSpots = data.optJSONArray("spots") ?: JSONArray()
                    cloudTheme = data.optJSONObject("theme_settings") ?: JSONObject()
                } catch (exception: java.io.IOException) {
                    if (exception.message?.contains("HTTP 404") != true) throw exception
                }
                val serverSpots = apiClient.getJson(baseUrl, "spots")
                    .optJSONArray("spots") ?: JSONArray()
                val payload = JSONObject()
                    .put("favourite_sets", JSONArray(currentSets))
                    .put("bookmarked_stations", JSONArray(currentStations))
                    .put("bookmarked_spots", JSONArray(currentSpotBookmarks))
                    .put("spots", if (syncedSpots.length() > 0) syncedSpots else serverSpots)
                    .put("theme_settings", JSONObject()
                        .put("map_style", preferences.getString(MAP_STYLE_KEY, STYLE_OSM))
                        .put("remote", cloudTheme))
                apiClient.postJson(
                    baseUrl,
                    "sync",
                    JSONObject().put("data", payload),
                    token
                )
                preferences.edit()
                    .putStringSet(FAVORITE_SETS_KEY, currentSets)
                    .putString(BOOKMARKED_STATIONS_KEY, currentStations.joinToString(","))
                    .putString(BOOKMARKED_SPOTS_KEY, currentSpotBookmarks.joinToString(","))
                    .putString(SYNCED_SPOTS_KEY, payload.getJSONArray("spots").toString())
                    .apply()
                loadRemoteOverlays()
                android.widget.Toast.makeText(this@MainActivity, "Sync complete", android.widget.Toast.LENGTH_SHORT).show()
            } catch (exception: Exception) {
                android.widget.Toast.makeText(
                    this@MainActivity,
                    "Sync failed: ${exception.message}",
                    android.widget.Toast.LENGTH_LONG
                ).show()
            }
        }
    }

    private fun updateFavoriteBanner(vehicles: List<TrackedVehicle>) {
        if (!::favoriteBanner.isInitialized) return
        val favourites = preferences.getStringSet(FAVORITE_SETS_KEY, emptySet()).orEmpty()
        if (favourites.isEmpty()) {
            favoriteBanner.visibility = View.GONE
            activeFavoriteSets = emptySet()
            return
        }
        val matches = vehicles.filter { vehicle ->
            favourites.any { favourite ->
                if (favourite.equals("Freight", ignoreCase = true)) vehicle.isFreight
                else vehicle.setName.contains(favourite, ignoreCase = true) ||
                    vehicle.vehicleClass.contains(favourite, ignoreCase = true)
            }
        }
        val active = matches.map { it.setName.ifBlank { it.vehicleClass.ifBlank { "Freight" } } }
            .toSet()
        favoriteBanner.visibility = if (matches.isEmpty()) View.GONE else View.VISIBLE
        if (matches.isNotEmpty()) {
            val first = matches.first()
            favoriteBanner.text = "★ ${first.setName.ifBlank { first.vehicleClass.ifBlank { "Freight" } }} active · ${first.destination}"
        }
        val newlyActive = active - activeFavoriteSets
        if (preferences.getBoolean(NOTIFICATIONS_KEY, false) && newlyActive.isNotEmpty()) {
            matches.firstOrNull { it.setName.ifBlank { it.vehicleClass.ifBlank { "Freight" } } in newlyActive }
                ?.let { notifyFavourite(it) }
        }
        val now = System.currentTimeMillis()
        if (preferences.getBoolean(NOTIFICATIONS_KEY, false)) {
            matches.filterNot {
                it.setName.ifBlank { it.vehicleClass.ifBlank { "Freight" } } in newlyActive
            }.forEach { vehicle ->
                val target = bookmarkedTargets
                    .map { it to haversineMetres(vehicle.latitude, vehicle.longitude, it.latitude, it.longitude) }
                    .filter { (_, distance) -> distance <= FAVOURITE_APPROACH_METRES }
                    .minByOrNull { (_, distance) -> distance }
                    ?.first
                    ?: return@forEach
                val notificationKey = "${vehicle.id}:${target.id}"
                val lastNotified = approachNotificationTimes[notificationKey] ?: 0L
                if (now - lastNotified >= FAVOURITE_APPROACH_COOLDOWN_MS) {
                    notifyFavourite(vehicle, "Approaching ${target.name}")
                    approachNotificationTimes[notificationKey] = now
                }
            }
        }
        approachNotificationTimes.entries.removeAll {
            now - it.value > APPROACH_NOTIFICATION_RETENTION_MS
        }
        activeFavoriteSets = active
    }

    private fun notifyFavourite(vehicle: TrackedVehicle, detail: String? = null) {
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) !=
            android.content.pm.PackageManager.PERMISSION_GRANTED
        ) return
        val manager = getSystemService(NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            manager.createNotificationChannel(
                NotificationChannel(
                    NOTIFICATION_CHANNEL_ID,
                    "Favourite trains",
                    NotificationManager.IMPORTANCE_DEFAULT
                )
            )
        }
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, NOTIFICATION_CHANNEL_ID)
        } else {
            Notification.Builder(this)
        }
        val notification = builder.setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Favourite train spotted")
            .setContentText(
                listOfNotNull(
                    vehicle.setName.ifBlank { vehicle.vehicleClass }.takeIf { it.isNotBlank() },
                    detail ?: vehicle.destination
                ).joinToString(" · ")
            )
            .setAutoCancel(true)
            .build()
        manager.notify(vehicle.id.hashCode(), notification)
    }

    private fun toFeatureCollectionJson(vehicles: List<TrackedVehicle>): String {
        val features = JSONArray()
        vehicles.forEach { vehicle ->
            val geometry = JSONObject()
                .put("type", "Point")
                .put("coordinates", JSONArray().put(vehicle.longitude).put(vehicle.latitude))
            val properties = JSONObject()
                .put("vehicle_id", vehicle.id)
                .put("marker_label", if (vehicle.isFreight) "F" else vehicle.markerLabel)
                .put("marker_color", if (vehicle.isFreight) "#FF7B3D" else vehicle.routeColor)
                .put("label_color", vehicle.textColor)
            features.put(
                JSONObject()
                    .put("type", "Feature")
                    .put("geometry", geometry)
                    .put("properties", properties)
            )
        }
        return JSONObject()
            .put("type", "FeatureCollection")
            .put("features", features)
            .toString()
    }

    private fun bearingDirection(bearing: Double): String {
        val directions = arrayOf("N", "NE", "E", "SE", "S", "SW", "W", "NW")
        return directions[(Math.round(bearing / 45.0).toInt() % directions.size + directions.size) % directions.size]
    }

    private fun actionButton(text: String, description: String, action: () -> Unit): TextView =
        TextView(this).apply {
            this.text = text
            textSize = 20f
            gravity = Gravity.CENTER
            setTextColor(TEXT_PRIMARY)
            contentDescription = description
            background = roundedBackground(ROW, 11, PANEL_BORDER)
            isClickable = true
            isFocusable = true
            setOnClickListener { action() }
            layoutParams = LinearLayout.LayoutParams(dp(42), dp(42)).apply {
                leftMargin = dp(7)
            }
        }

    private fun label(text: String, size: Float, color: Int, bold: Boolean = false) =
        TextView(this).apply {
            this.text = text
            textSize = size
            setTextColor(color)
            if (bold) typeface = Typeface.create("sans-serif", Typeface.BOLD)
        }

    private fun roundedBackground(color: Int, radiusDp: Int, stroke: Int? = null) =
        GradientDrawable().apply {
            setColor(color)
            cornerRadius = dp(radiusDp).toFloat()
            if (stroke != null) setStroke(dp(1), stroke)
        }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    override fun onStart() {
        super.onStart()
        mapView.onStart()
    }

    override fun onResume() {
        super.onResume()
        mapView.onResume()
        screenActive = true
        if (mapReady) startPolling()
    }

    override fun onPause() {
        screenActive = false
        pollingJob?.cancel()
        pollingJob = null
        refreshJob?.cancel()
        refreshJob = null
        refreshPending = false
        mapView.onPause()
        super.onPause()
    }

    override fun onStop() {
        mapView.onStop()
        super.onStop()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        mapView.onSaveInstanceState(outState)
        super.onSaveInstanceState(outState)
    }

    override fun onLowMemory() {
        super.onLowMemory()
        mapView.onLowMemory()
    }

    override fun onDestroy() {
        activityScope.cancel()
        mapView.onDestroy()
        super.onDestroy()
    }

    companion object {
        private const val PREFERENCES_NAME = "openrails_native"
        private const val API_BASE_URL_KEY = "api_base_url"
        private const val MAP_STYLE_KEY = "map_style"
        private const val FAVORITE_SETS_KEY = "favorite_sets"
        private const val BOOKMARKED_STATIONS_KEY = "bookmarked_stations"
        private const val BOOKMARKED_SPOTS_KEY = "bookmarked_spots"
        private const val NOTIFICATIONS_KEY = "favorite_notifications"
        private const val SYNC_TOKEN_KEY = "sync_token"
        private const val SYNCED_SPOTS_KEY = "synced_spots"
        private const val OVERLAY_DEPOTS = "overlay_depots"
        private const val OVERLAY_FREIGHT = "overlay_freight"
        private const val OVERLAY_CROSSINGS = "overlay_crossings"
        private const val OVERLAY_SPOTS = "overlay_spots"
        private const val OVERLAY_STATIONS = "overlay_stations"
        private const val STYLE_OSM = "osm"
        private const val STYLE_LIGHT = "light"
        private const val STYLE_DARK = "dark"
        private const val STYLE_RAILWAY = "railway"
        private const val NOTIFICATION_CHANNEL_ID = "favourite-trains"
        private const val NOTIFICATION_PERMISSION_REQUEST = 41
        private const val FAVOURITE_APPROACH_METRES = 1_000.0
        private const val FAVOURITE_APPROACH_COOLDOWN_MS = 15 * 60 * 1000L
        private const val APPROACH_NOTIFICATION_RETENTION_MS = 24 * 60 * 60 * 1000L
        private const val REFRESH_INTERVAL_MS = 15_000L
        private const val MAX_VISIBLE_LIST_ITEMS = 30
        private const val TRAIN_SOURCE_ID = "sydney-trains-source"
        private const val TRAIN_LAYER_ID = "sydney-trains-markers"
        private const val TRAIN_LABEL_LAYER_ID = "sydney-trains-labels"
        private const val MAINTENANCE_SOURCE_ID = "maintenance-centres-source"
        private const val MAINTENANCE_LAYER_ID = "maintenance-centres-fill"
        private const val FREIGHT_ROUTE_SOURCE_ID = "freight-route-source"
        private const val FREIGHT_ROUTE_LAYER_ID = "freight-route-line"
        private const val CROSSING_SOURCE_ID = "level-crossings-source"
        private const val CROSSING_LAYER_ID = "level-crossings-markers"
        private const val SPOTS_SOURCE_ID = "railfan-spots-source"
        private const val SPOTS_LAYER_ID = "railfan-spots-markers"
        private const val SPOTS_LABEL_LAYER_ID = "railfan-spots-labels"
        private const val STATIONS_SOURCE_ID = "stations-source"
        private const val STATIONS_LAYER_ID = "stations-markers"
        private const val STATIONS_LABEL_LAYER_ID = "stations-labels"
        private const val EMPTY_FEATURE_COLLECTION = "{\"type\":\"FeatureCollection\",\"features\":[]}"
        private val FREIGHT_COLOR = Color.rgb(255, 123, 61)
        private const val SYDNEY_LATITUDE = -33.8688
        private const val SYDNEY_LONGITUDE = 151.2093
        private const val SYDNEY_ZOOM = 10.4

        private val BACKGROUND = Color.rgb(11, 17, 25)
        private val PANEL = Color.rgb(16, 25, 35)
        private val PANEL_BORDER = Color.rgb(43, 59, 77)
        private val INPUT = Color.rgb(13, 21, 30)
        private val ROW = Color.rgb(20, 30, 41)
        private val ROW_BORDER = Color.rgb(37, 51, 68)
        private val TEXT_PRIMARY = Color.rgb(234, 241, 247)
        private val TEXT_MUTED = Color.rgb(140, 157, 174)
        private val TEXT_DIM = Color.rgb(96, 114, 132)
    }
}
