// WXC_MANAGED_GLOBAL_SCRIPT v2
// 用途：配合视频号下载器（v261123+）的 inject.globalScript 功能，为「视频号关键词选题雷达」技能切换微信内部搜索方式。
// 规则：
// 1. 只拦截带 "wxcScene:" 前缀的搜索请求；不带前缀的所有请求原样交给下载器，不影响现有技能。
// 2. 搜索方式编号使用白名单 [13, 19, 20, 21, 22, 23]，不在白名单内直接报错，不调用微信。
// 3. 收到 "wxcScene:probe" 时不向微信发搜索请求，只回传探活标记与内部入口状态。
// 来源：视频号选题雷达（维护用/源码/common/wxc/inject/global.js）

(function (root) {
  "use strict";

  var SCRIPT_MARKER = "WXC_MANAGED_GLOBAL_SCRIPT";
  var SCRIPT_VERSION = "2";
  var PREFIX = "wxcScene:";
  var ALLOWED_SCENES = [13, 19, 20, 21, 22, 23];

  function safeDecode(value) {
    if (!value) {
      return "";
    }
    var raw = String(value);
    try {
      return decodeURIComponent(raw);
    } catch (_err) {
      return raw;
    }
  }

  function hasFinderSearch() {
    return !!(
      root &&
      root.WXU &&
      root.WXU.API2 &&
      typeof root.WXU.API2.finderSearch === "function"
    );
  }

  function sendResp(socket, id, body) {
    if (socket && typeof socket.send === "function") {
      socket.send(JSON.stringify({ id: id, data: body }));
    }
  }

  function wrapHandleApiCall(methods) {
    var orig = methods.__wx_handle_api_call;
    if (typeof orig !== "function") {
      return false;
    }
    if (orig.__wxc_wrapped) {
      return true;
    }

    var wrapped = async function (msg, socket) {
      if (!msg || msg.key !== "key:channels:contact_list") {
        return orig.call(this, msg, socket);
      }
      var data = msg.data || {};
      var keyword = typeof data.keyword === "string" ? data.keyword : "";
      if (keyword.indexOf(PREFIX) !== 0) {
        return orig.call(this, msg, socket);
      }

      var id = msg.id;
      var rest = keyword.slice(PREFIX.length);

      if (rest === "probe") {
        sendResp(socket, id, {
          errCode: 0,
          errMsg: "",
          data: { infoList: [], objectList: [] },
          wxc_shim: 1,
          wxc_shim_version: SCRIPT_VERSION,
          wxc_marker: SCRIPT_MARKER,
          has_finder_search: hasFinderSearch(),
          allowed_scenes: ALLOWED_SCENES.slice(),
        });
        return;
      }

      var sep = rest.indexOf(":");
      if (sep === -1) {
        sendResp(socket, id, {
          errCode: 4001,
          errMsg: "搜索方式前缀格式不正确",
          wxc_shim: 1,
          wxc_shim_version: SCRIPT_VERSION,
          wxc_error: "invalid_format",
        });
        return;
      }

      var sceneText = rest.slice(0, sep);
      var query = rest.slice(sep + 1).trim();
      var scene = /^\d+$/.test(sceneText) ? Number(sceneText) : NaN;
      if (ALLOWED_SCENES.indexOf(scene) === -1) {
        sendResp(socket, id, {
          errCode: 4001,
          errMsg: "不支持的搜索方式编号：" + sceneText,
          wxc_shim: 1,
          wxc_shim_version: SCRIPT_VERSION,
          wxc_error: "scene_not_allowed",
        });
        return;
      }

      if (!query) {
        sendResp(socket, id, {
          errCode: 4002,
          errMsg: "搜索关键词不能为空",
          wxc_shim: 1,
          wxc_shim_version: SCRIPT_VERSION,
          wxc_scene: scene,
          wxc_error: "empty_keyword",
        });
        return;
      }

      if (!hasFinderSearch()) {
        sendResp(socket, id, {
          errCode: 5001,
          errMsg: "微信视频号页面内部搜索入口不可用（finderSearch 缺失）",
          wxc_shim: 1,
          wxc_shim_version: SCRIPT_VERSION,
          wxc_scene: scene,
          wxc_error: "finder_search_missing",
        });
        return;
      }

      var payload = {
        query: query,
        scene: scene,
        lastBuff: safeDecode(data.next_marker),
        requestId: String(Date.now()),
      };

      try {
        var r = await root.WXU.API2.finderSearch(payload);
        var out = r && typeof r === "object" ? Object.assign({}, r) : { data: r };
        out.wxc_shim = 1;
        out.wxc_shim_version = SCRIPT_VERSION;
        out.wxc_scene = scene;
        out.payload = payload;
        sendResp(socket, id, out);
      } catch (err) {
        sendResp(socket, id, {
          errCode: 5002,
          errMsg: err && err.message ? err.message : String(err || "finderSearch failed"),
          wxc_shim: 1,
          wxc_shim_version: SCRIPT_VERSION,
          wxc_scene: scene,
          wxc_error: "finder_search_failed",
          payload: payload,
        });
      }
    };

    wrapped.__wxc_wrapped = true;
    wrapped.__wxc_version = SCRIPT_VERSION;
    methods.__wx_handle_api_call = wrapped;
    return true;
  }

  function install() {
    if (
      root &&
      root.ws_client$ &&
      root.ws_client$.methods &&
      wrapHandleApiCall(root.ws_client$.methods)
    ) {
      return true;
    }
    return false;
  }

  function keepInstalled() {
    // 微信启动时等待入口就绪。重连后入口可能被替换，装好后也继续检查。
    var delay = 500;
    try {
      if (install()) {
        delay = 2000;
      }
    } finally {
      var timer = setTimeout(keepInstalled, delay);
      if (timer && typeof timer.unref === "function") {
        timer.unref();
      }
    }
  }

  keepInstalled();

  if (typeof module !== "undefined" && module.exports) {
    module.exports = {
      SCRIPT_MARKER: SCRIPT_MARKER,
      SCRIPT_VERSION: SCRIPT_VERSION,
      PREFIX: PREFIX,
      ALLOWED_SCENES: ALLOWED_SCENES,
      install: install,
    };
  }
})(typeof window !== "undefined" ? window : globalThis);
