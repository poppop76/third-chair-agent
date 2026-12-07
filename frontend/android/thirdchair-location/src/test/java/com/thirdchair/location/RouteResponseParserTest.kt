package com.thirdchair.location

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 路线响应的解析测试。
 *
 * 这几段是最容易错的地方：
 *   - 高德的 status 是**字符串** "1"（写成数字 1 会被当成失败）；
 *   - 百度 / 腾讯的 status 是**数字** 0；
 *   - 三家的字段名不一样（route.paths / result.routes）。
 *
 * 解析抽成了纯函数，所以能在这里验——
 * 不然这些错误要到真机上调接口才能发现。
 */
class RouteResponseParserTest {

    @Test
    fun amapSuccessIsParsed() {
        // **真实捕获的高德 v5 响应**（2026-12-07 实测）。
        //
        // 之前这里用的是手编的 {"distance":12345.6,"duration":1820}——
        // 那是 v3 的老结构，测试照样绿，但线上拿到的时长会是 0。
        // 测试数据必须来自**真实响应**，不然给的是假信心。
        val json = """
            {"status":"1","info":"OK","infocode":"10000","count":"1","route":{
            "origin":"116.397428,39.90923","destination":"116.398,39.912","paths":[
            {"distance":"607","cost":{"duration":"486"},"steps":[
            {"instruction":"向北步行391米右转","orientation":"北","road_name":"","step_distance":"391"},
            {"instruction":"沿东华门路向东步行103米右转","orientation":"东","road_name":"东华门路","step_distance":"103"}]}]}}
        """.trimIndent()
        val r = RouteResponseParser.parseAmap(json, "amap")
        assertTrue(r.ok)
        assertEquals(607.0, r.distanceMeters, 0.01)
        // v5 的时长在 cost.duration —— 之前读错了位置，这里会绿
        assertEquals(486, r.durationSeconds)
        assertFalse(r.isEstimated)
    }

    @Test
    fun amapStatusIsAStringNotANumber() {
        // 高德返回的是 "1"。如果哪天它改成数字 1，这里会红——
        // 那说明我们的判断写死了字符串，要跟着改。
        val json = """{"status":1,"info":"OK","route":{"paths":[]}}"""
        val r = RouteResponseParser.parseAmap(json, "amap")
        assertFalse("status 必须是字符串 \"1\"", r.ok)
    }

    @Test
    fun baiduSuccessIsParsed() {
        val json = """
            {"status":0,"message":"OK","result":{"routes":[
              {"distance":9800,"duration":1500}]}}
        """.trimIndent()
        val r = RouteResponseParser.parseBaidu(json, "baidu")
        assertTrue(r.ok)
        assertEquals(9800.0, r.distanceMeters, 0.01)
        assertEquals(1500, r.durationSeconds)
    }

    @Test
    fun tencentSuccessIsParsed() {
        val json = """
            {"status":0,"message":"query ok","result":{"routes":[
              {"distance":15400,"duration":2000,"polyline":"xxx"}]}}
        """.trimIndent()
        val r = RouteResponseParser.parseTencent(json, "tencent")
        assertTrue(r.ok)
        assertEquals(15400.0, r.distanceMeters, 0.01)
        assertEquals(2000, r.durationSeconds)
    }

    @Test
    fun errorStatusIsNotSilentlyTreatedAsSuccess() {
        val baidu = """{"status":3,"message":"AK参数错误"}"""
        assertFalse(RouteResponseParser.parseBaidu(baidu, "baidu").ok)

        val tencent = """{"status":110,"message":"此key未开启此产品"}"""
        assertFalse(RouteResponseParser.parseTencent(tencent, "tencent").ok)

        val amap = """{"status":"0","info":"INVALID_USER_KEY"}"""
        assertFalse(RouteResponseParser.parseAmap(amap, "amap").ok)
    }

    @Test
    fun emptyRouteIsAFailureNotAZeroDistance() {
        val json = """{"status":0,"message":"OK","result":{"routes":[]}}"""
        val r = RouteResponseParser.parseBaidu(json, "baidu")
        assertFalse(r.ok)
        assertEquals(0.0, r.distanceMeters, 0.0)
    }

    @Test
    fun brokenJsonIsAFailureNotACrash() {
        val r = RouteResponseParser.parseAmap("not json at all", "amap")
        assertFalse(r.ok)
        assertTrue(r.isEstimated)
    }
}
