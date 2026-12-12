#!/usr/bin/env python3
"""Configure Android PiP and cleartext networking for user-supplied stream URLs."""
from pathlib import Path
import re

manifest = Path("android/app/src/main/AndroidManifest.xml")
content = manifest.read_text()

application_match = re.search(r"<application\\b[^>]*>", content, flags=re.DOTALL)
if not application_match:
    raise SystemExit("Android application declaration not found")
application = application_match.group(0)
if "android:usesCleartextTraffic=" not in application:
    application = application[:-1] + ' android:usesCleartextTraffic="true">'
    content = content[:application_match.start()] + application + content[application_match.end():]
match = re.search(r"<activity\b[^>]*>", content, flags=re.DOTALL)
if not match:
    raise SystemExit("Flutter MainActivity declaration not found")
activity = match.group(0)
for attribute in (
    'android:supportsPictureInPicture="true"',
    'android:resizeableActivity="true"',
):
    if attribute not in activity:
        activity = activity[:-1] + " " + attribute + ">"
config = re.search(r'android:configChanges="([^"]*)"', activity)
required = ("screenSize", "smallestScreenSize", "screenLayout", "orientation")
if config:
    values = config.group(1).split("|")
    values.extend(value for value in required if value not in values)
    activity = activity[:config.start(1)] + "|".join(values) + activity[config.end(1):]
else:
    activity = activity[:-1] + ' android:configChanges="' + "|".join(required) + '">'
manifest.write_text(content[:match.start()] + activity + content[match.end():])

activities = (
    list(Path("android/app/src/main").rglob("MainActivity.kt"))
    + list(Path("android/app/src/main").rglob("MainActivity.java"))
)
if len(activities) != 1:
    raise SystemExit(f"Expected one generated MainActivity.kt/java, found {len(activities)}")
activity_file = activities[0]
original = activity_file.read_text()
package_match = re.search(r"^package\s+([A-Za-z0-9_.]+)\s*;?", original, re.MULTILINE)
if not package_match:
    raise SystemExit("Could not determine generated MainActivity package")
package = package_match.group(1)

if activity_file.suffix == ".kt":
    source = f'''package {package}

import android.app.PictureInPictureParams
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.os.Build
import android.util.Rational
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {{
    private var pipChannel: MethodChannel? = null
    private var pipAutoEnterEnabled = false

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {{
        super.configureFlutterEngine(flutterEngine)
        pipChannel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "cricket_guru/pip")
        pipChannel?.setMethodCallHandler {{ call, result ->
            when (call.method) {{
                "isPictureInPictureSupported" -> {{
                    result.success(
                        Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
                        packageManager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)
                    )
                }}
                "setAutoEnterEnabled" -> {{
                    pipAutoEnterEnabled = call.argument<Boolean>("enabled") ?: false
                    updatePictureInPictureParams(pipAutoEnterEnabled)
                    result.success(null)
                }}
                "enterPictureInPicture" -> {{
                    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O ||
                        !packageManager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) {{
                        result.error("PIP_UNAVAILABLE", "Picture-in-Picture is not supported", null)
                    }} else {{
                        val entered = enterPictureInPictureMode(
                            PictureInPictureParams.Builder().setAspectRatio(Rational(16, 9)).build()
                        )
                        result.success(entered)
                    }}
                }}
                else -> result.notImplemented()
            }}
        }}
    }}

    private fun updatePictureInPictureParams(enabled: Boolean) {{
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
            packageManager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) {{
            val builder = PictureInPictureParams.Builder().setAspectRatio(Rational(16, 9))
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) builder.setAutoEnterEnabled(enabled)
            setPictureInPictureParams(builder.build())
        }}
    }}

    override fun onUserLeaveHint() {{
        super.onUserLeaveHint()
        if (pipAutoEnterEnabled && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
            Build.VERSION.SDK_INT < Build.VERSION_CODES.S &&
            packageManager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) {{
            enterPictureInPictureMode(
                PictureInPictureParams.Builder().setAspectRatio(Rational(16, 9)).build()
            )
        }}
    }}

    override fun onPictureInPictureModeChanged(inPip: Boolean, newConfig: Configuration) {{
        super.onPictureInPictureModeChanged(inPip, newConfig)
        pipChannel?.invokeMethod("onPipModeChanged", inPip)
    }}

    override fun onPause() {{
        super.onPause()
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O || !isInPictureInPictureMode) {{
            pipChannel?.invokeMethod("pausePlaybackOutsidePip", null)
        }}
    }}
}}
'''
else:
    source = f'''package {package};

import android.app.PictureInPictureParams;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.os.Build;
import android.util.Rational;
import io.flutter.embedding.android.FlutterActivity;
import io.flutter.embedding.engine.FlutterEngine;
import io.flutter.plugin.common.MethodChannel;

public class MainActivity extends FlutterActivity {{
    private MethodChannel pipChannel;
    private boolean pipAutoEnterEnabled = false;

    @Override
    public void configureFlutterEngine(FlutterEngine flutterEngine) {{
        super.configureFlutterEngine(flutterEngine);
        pipChannel = new MethodChannel(flutterEngine.getDartExecutor().getBinaryMessenger(), "cricket_guru/pip");
        pipChannel.setMethodCallHandler((call, result) -> {{
            if ("isPictureInPictureSupported".equals(call.method)) {{
                result.success(Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
                    getPackageManager().hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE));
            }} else if ("setAutoEnterEnabled".equals(call.method)) {{
                Boolean enabled = call.argument("enabled");
                pipAutoEnterEnabled = Boolean.TRUE.equals(enabled);
                updatePictureInPictureParams(pipAutoEnterEnabled);
                result.success(null);
            }} else if ("enterPictureInPicture".equals(call.method)) {{
                if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O ||
                    !getPackageManager().hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) {{
                    result.error("PIP_UNAVAILABLE", "Picture-in-Picture is not supported", null);
                }} else {{
                    boolean entered = enterPictureInPictureMode(
                        new PictureInPictureParams.Builder().setAspectRatio(new Rational(16, 9)).build()
                    );
                    result.success(entered);
                }}
            }} else {{
                result.notImplemented();
            }}
        }});
    }}

    private void updatePictureInPictureParams(boolean enabled) {{
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
            getPackageManager().hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) {{
            PictureInPictureParams.Builder builder = new PictureInPictureParams.Builder()
                .setAspectRatio(new Rational(16, 9));
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) builder.setAutoEnterEnabled(enabled);
            setPictureInPictureParams(builder.build());
        }}
    }}

    @Override
    public void onUserLeaveHint() {{
        super.onUserLeaveHint();
        if (pipAutoEnterEnabled && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
            Build.VERSION.SDK_INT < Build.VERSION_CODES.S &&
            getPackageManager().hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) {{
            enterPictureInPictureMode(
                new PictureInPictureParams.Builder().setAspectRatio(new Rational(16, 9)).build()
            );
        }}
    }}

    @Override
    public void onPictureInPictureModeChanged(boolean inPip, Configuration newConfig) {{
        super.onPictureInPictureModeChanged(inPip, newConfig);
        if (pipChannel != null) pipChannel.invokeMethod("onPipModeChanged", inPip);
    }}

    @Override
    protected void onPause() {{
        super.onPause();
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O || !isInPictureInPictureMode()) {{
            if (pipChannel != null) pipChannel.invokeMethod("pausePlaybackOutsidePip", null);
        }}
    }}
}}
'''
activity_file.write_text(source)
print("Configured PiP manifest and native enter/auto-enter callbacks.")
