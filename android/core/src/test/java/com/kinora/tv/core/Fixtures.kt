package com.kinora.tv.core

/** Reads an answer recorded from the server's serializers, kept under test resources/fixtures. */
object Fixtures {
    fun read(name: String): String {
        val stream = Fixtures::class.java.getResourceAsStream("/fixtures/$name.json")
            ?: error("No fixture named $name")
        return stream.bufferedReader().use { it.readText() }
    }
}
