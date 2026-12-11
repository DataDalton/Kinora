# kotlinx.serialization keeps the generated serializers of the API models through its own
# bundled rules. The models are kept whole so field names always match the server's JSON.
-keep class com.kinora.tv.core.model.** { *; }
