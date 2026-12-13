const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const collector = require('./xhs-note-collector.user.js');

const FIXTURE_PATH = path.join(__dirname, 'fixtures', 'p28b-compatible-export.txt');

function memoryStorage(initial = {}) {
  const data = { ...initial };
  return {
    getItem: (key) => (key in data ? data[key] : null),
    setItem: (key, value) => {
      data[key] = String(value);
    },
    removeItem: (key) => {
      delete data[key];
    },
  };
}

const NOTE_ID = '64a1b2c3d4e5f67890123456';

// 一个最小假 DOM，只实现 toast/状态栏依赖的 createElement/getElementById/body。
function fakeDocument() {
  const body = {
    children: [],
    appendChild(element) {
      element.parentNode = body;
      body.children.push(element);
    },
  };
  const elementsById = new Map();
  return {
    body,
    elementsById,
    createElement() {
      const element = {
        style: {},
        parentNode: null,
        textContent: '',
        appendChild(child) {
          child.parentNode = element;
        },
        remove() {
          if (element.parentNode) {
            const index = element.parentNode.children.indexOf(element);
            if (index >= 0) element.parentNode.children.splice(index, 1);
            element.parentNode = null;
          }
        },
      };
      return element;
    },
    getElementById(id) {
      if (elementsById.has(id)) return elementsById.get(id);
      return body.children.find((element) => element.id === id) || null;
    },
  };
}

function throwingStorage(message) {
  return {
    getItem: () => null,
    setItem: () => {
      throw new Error(message);
    },
    removeItem: () => {
      throw new Error(message);
    },
  };
}

test('extracts stable identity from supported note paths', () => {
  assert.deepEqual(
    collector.extractStableIdentity(`https://www.xiaohongshu.com/explore/${NOTE_ID}?xsec_token=redacted&xsec_source=pc_feed#detail`),
    {
      noteId: NOTE_ID,
      canonicalUrl: `https://www.xiaohongshu.com/explore/${NOTE_ID}`,
    },
  );
  assert.deepEqual(
    collector.extractStableIdentity(`https://www.xiaohongshu.com/discovery/item/${NOTE_ID}?utm_source=test`),
    {
      noteId: NOTE_ID,
      canonicalUrl: `https://www.xiaohongshu.com/discovery/item/${NOTE_ID}`,
    },
  );
});

test('same note parameters produce one canonical URL and unsupported identity fails safely', () => {
  const first = collector.extractStableIdentity(`https://www.xiaohongshu.com/explore/${NOTE_ID}?xsec_token=a`);
  const second = collector.extractStableIdentity(`https://www.xiaohongshu.com/explore/${NOTE_ID}?xsec_token=b&xsec_source=search`);
  assert.equal(first.canonicalUrl, second.canonicalUrl);
  assert.deepEqual(collector.extractStableIdentity('https://www.xiaohongshu.com/user/profile/demo'), {
    noteId: '',
    canonicalUrl: '',
  });
  assert.deepEqual(collector.extractStableIdentity('https://example.com/explore/abc'), {
    noteId: '',
    canonicalUrl: '',
  });
});

test('description keeps real text while hashtags remain separate', () => {
  assert.deepEqual(collector.splitDescriptionAndHashtags('真实正文。 #学习方法 ＃五年级'), {
    description: '真实正文。',
    hashtags: ['#学习方法', '＃五年级'],
  });
  assert.deepEqual(collector.splitDescriptionAndHashtags('#家庭教育 #学习习惯'), {
    description: '',
    hashtags: ['#家庭教育', '#学习习惯'],
  });
});

test('publish date text separates supported date fragments from location text', () => {
  assert.deepEqual(collector.splitPublishDateText('07-21 广东'), {
    dateText: '07-21',
    locationText: '广东',
  });
  assert.deepEqual(collector.splitPublishDateText('07-21 发布于广东'), {
    dateText: '07-21',
    locationText: '广东',
  });
  assert.deepEqual(collector.splitPublishDateText('发布于 07-21 广东'), {
    dateText: '07-21',
    locationText: '广东',
  });
  assert.deepEqual(collector.splitPublishDateText('2026/07/21'), {
    dateText: '2026/07/21',
    locationText: '',
  });
});

test('content type follows structural evidence and ignores image count', () => {
  assert.equal(collector.detectContentType({ structureType: 'regular', description: '正文', imageCount: 8 }), '普通图文');
  assert.equal(collector.detectContentType({ structureType: 'longform', description: '', imageCount: 2 }), '纯图片长文');
  assert.equal(collector.detectContentType({ structureType: 'longform', description: '页面正文', imageCount: 2 }), '混合长文');
  assert.equal(collector.detectContentType({ structureType: 'video', description: '', imageCount: 1 }), '视频');
  assert.equal(collector.detectContentType({ structureType: 'unknown', description: '正文', imageCount: 20 }), '待确认');
});

test('media candidates are scoped, ordered, deduplicated and require cover evidence', () => {
  const media = collector.classifyMediaCandidates([
    { url: 'https://img.example/cover.jpg?trace=1', role: 'carousel', order: 0, visible: true, width: 1080, height: 1440 },
    { url: 'https://img.example/body.jpg?trace=1', role: 'carousel', order: 1, visible: true, width: 1080, height: 1440 },
    { url: 'https://img.example/body.jpg?trace=2', role: 'carousel', order: 2, visible: true, width: 1080, height: 1440 },
    { url: 'https://img.example/search.png', role: 'control', order: 3, visible: true, width: 24, height: 24 },
    { url: 'https://img.example/activity.png', role: 'activity', order: 4, visible: true, width: 300, height: 300 },
    { url: 'https://img.example/recommend.jpg', role: 'recommendation', order: 5, visible: true, width: 1080, height: 1440 },
  ]);
  assert.equal(media.coverUrl, 'https://img.example/cover.jpg?trace=1');
  assert.deepEqual(media.bodyImageUrls, ['https://img.example/body.jpg?trace=1']);
  assert.deepEqual(media.allImageUrls, [
    'https://img.example/cover.jpg?trace=1',
    'https://img.example/body.jpg?trace=1',
  ]);

  const uncertain = collector.classifyMediaCandidates([
    { url: 'https://img.example/long.jpg', role: 'longform', order: 0, visible: true, width: 1080, height: 2200 },
  ]);
  assert.equal(uncertain.coverUrl, '');
  assert.deepEqual(uncertain.bodyImageUrls, ['https://img.example/long.jpg']);
});

test('swiper logical indexes restore reading order before duplicate slide nodes', () => {
  const media = collector.classifyMediaCandidates([
    { url: 'https://img.example/page-5.jpg', role: 'carousel', order: 4, duplicateSlide: true, visible: true, width: 1080, height: 1440 },
    { url: 'https://img.example/page-1.jpg', role: 'carousel', order: 0, visible: true, width: 1080, height: 1440 },
    { url: 'https://img.example/page-2.jpg', role: 'carousel', order: 1, visible: true, width: 1080, height: 1440 },
    { url: 'https://img.example/page-3.jpg', role: 'carousel', order: 2, visible: true, width: 1080, height: 1440 },
    { url: 'https://img.example/page-4.jpg', role: 'carousel', order: 3, visible: true, width: 1080, height: 1440 },
    { url: 'https://img.example/page-5.jpg', role: 'carousel', order: 4, visible: true, width: 1080, height: 1440 },
    { url: 'https://img.example/page-1.jpg', role: 'carousel', order: 0, duplicateSlide: true, visible: true, width: 1080, height: 1440 },
  ]);
  assert.equal(media.coverUrl, 'https://img.example/page-1.jpg');
  assert.deepEqual(media.bodyImageUrls, [
    'https://img.example/page-2.jpg',
    'https://img.example/page-3.jpg',
    'https://img.example/page-4.jpg',
    'https://img.example/page-5.jpg',
  ]);
});

test('media export removes xsec parameters without discarding required image transforms', () => {
  assert.equal(
    collector.sanitizeMediaUrl('https://img.example/photo.jpg?x-oss-process=resize&xsec_token=redacted&xsec_source=feed#preview'),
    'https://img.example/photo.jpg?x-oss-process=resize',
  );
});

test('stash upsert replaces the same stable identity after edits or URL parameter changes', () => {
  const original = collector.upsertStash([], {
    noteId: NOTE_ID,
    canonicalUrl: `https://www.xiaohongshu.com/explore/${NOTE_ID}`,
    block: '原正文',
  });
  const edited = collector.upsertStash(original.items, {
    noteId: NOTE_ID,
    canonicalUrl: `https://www.xiaohongshu.com/explore/${NOTE_ID}`,
    block: '编辑后的正文',
  });
  assert.equal(edited.items.length, 1);
  assert.equal(edited.items[0].block, '编辑后的正文');
  assert.equal(edited.replaced, true);

  const changedParameters = collector.upsertStash(edited.items, {
    noteId: NOTE_ID,
    canonicalUrl: `https://www.xiaohongshu.com/explore/${NOTE_ID}?xsec_token=changed`,
    block: '参数变化',
  });
  assert.equal(changedParameters.items.length, 1);
});

test('stash rejects entries without stable identity and v1 data remains untouched by helpers', () => {
  assert.throws(
    () => collector.upsertStash([], { noteId: '', canonicalUrl: '', block: '身份不足' }),
    /稳定笔记身份/,
  );
  const legacy = ['旧版暂存正文'];
  assert.deepEqual(collector.inspectLegacyStash(JSON.stringify(legacy)), {
    count: 1,
    blocks: legacy,
  });
  assert.deepEqual(legacy, ['旧版暂存正文']);
});

test('export keeps the P28B field contract and strips temporary URL parameters', () => {
  const block = collector.buildNoteBlock({
    noteId: NOTE_ID,
    canonicalUrl: `https://www.xiaohongshu.com/explore/${NOTE_ID}`,
    title: '普通三图笔记',
    description: '真实正文',
    hashtags: ['#学习'],
    publishDate: '2026-07-15 10:20',
    publishLocation: '广东',
    contentType: '普通图文',
    coverUrl: 'https://img.example/cover.jpg',
    bodyImageUrls: ['https://img.example/body.jpg'],
    warnings: [],
  });
  assert.match(block, /^---笔记START---/);
  assert.match(block, /链接: https:\/\/www\.xiaohongshu\.com\/explore\//);
  assert.doesNotMatch(block, /xsec_token|xsec_source|笔记ID|格式版本|图片角色|提取来源/);
  assert.match(block, /内容类型: 普通图文/);
  assert.match(block, /正文:\n【页面描述】\n真实正文/);
  assert.match(block, /发布地区: 广东/);
  assert.match(block, /封面: https:\/\/img\.example\/cover\.jpg/);
  assert.match(block, /图片2: https:\/\/img\.example\/body\.jpg/);
  assert.match(block, /---笔记END---$/);
});

test('longform export states that OCR is pending and never claims complete body text', () => {
  const block = collector.buildNoteBlock({
    noteId: NOTE_ID,
    canonicalUrl: `https://www.xiaohongshu.com/discovery/item/${NOTE_ID}`,
    title: '纯图片长文',
    description: '',
    hashtags: ['#家庭教育'],
    publishDate: '',
    contentType: '纯图片长文',
    coverUrl: '',
    bodyImageUrls: ['https://img.example/long.jpg'],
    warnings: ['检测到长文图片，但 OCR 尚未完成'],
  });
  assert.match(block, /正文图片 OCR】\n\[未执行\]/);
  assert.match(block, /内容完整度: 不完整/);
  assert.match(block, /检测到长文图片，但 OCR 尚未完成/);
  assert.doesNotMatch(block, /内容完整度: 完整/);
});

test('fixture blocks stay fresh with the buildNoteBlock field contract', () => {
  const text = fs.readFileSync(FIXTURE_PATH, 'utf-8');
  const blocks = text
    .split('---笔记START---')
    .slice(1)
    .map((chunk) => `---笔记START---${chunk}`);
  assert.equal(blocks.length, 2, 'fixture 应包含 2 个笔记 block');

  const requiredLinePatterns = [
    /^标题: \S/m,
    /^链接: https:\/\/www\.xiaohongshu\.com\//m,
    /^发布时间: /m,
    /^内容类型: \S/m,
    /^正文:$/m,
    /^【页面描述】$/m,
    /^【话题标签】$/m,
    /^【封面 OCR】$/m,
    /^【正文图片 OCR】$/m,
    /^【采集状态】$/m,
    /^页面描述: /m,
    /^话题标签: /m,
    /^封面图: /m,
    /^封面 OCR: 未执行$/m,
    /^正文图片 OCR: 未执行$/m,
    /^图片数量: \d+$/m,
    /^内容完整度: /m,
    /^---笔记END---$/m,
  ];
  blocks.forEach((block, index) => {
    requiredLinePatterns.forEach((pattern) => {
      assert.match(block, pattern, `block ${index + 1} 缺少字段行: ${pattern}`);
    });
  });
});

test('edited content reclassifies a pure-image longform note into mixed longform with hashtags split out', () => {
  const note = {
    noteId: NOTE_ID,
    canonicalUrl: `https://www.xiaohongshu.com/explore/${NOTE_ID}`,
    title: '纯图片长文',
    description: '',
    hashtags: ['#家庭教育'],
    publishDate: '2026-07-14',
    contentType: '纯图片长文',
    coverUrl: '',
    bodyImageUrls: ['https://img.example/long-1.jpg'],
    warnings: [],
  };
  const edited = collector.noteWithEditedContent(note, '补写的正文要点 #家庭教育 #学习习惯');
  assert.equal(edited.contentType, '混合长文');
  assert.equal(edited.description, '补写的正文要点');
  assert.deepEqual(edited.hashtags, ['#家庭教育', '#学习习惯']);
  assert.equal(edited.title, note.title);
  assert.equal(edited.canonicalUrl, note.canonicalUrl);
  assert.equal(note.description, '', '原 note 对象不应被编辑内容污染');
  assert.equal(note.contentType, '纯图片长文');
});

test('stash chain replaces the same identity after edits and clears only the v2 key', () => {
  const storage = memoryStorage({
    [collector.LEGACY_STORAGE_KEY]: JSON.stringify(['旧版暂存正文']),
  });
  const note = {
    noteId: NOTE_ID,
    canonicalUrl: `https://www.xiaohongshu.com/explore/${NOTE_ID}`,
    title: '纯图片长文',
    description: '',
    hashtags: ['#家庭教育'],
    publishDate: '2026-07-14',
    contentType: '纯图片长文',
    coverUrl: '',
    bodyImageUrls: ['https://img.example/long-1.jpg'],
    warnings: [],
  };

  const first = collector.stashNote(note, '首次暂存的正文', storage);
  assert.equal(first.replaced, false);
  assert.equal(first.items.length, 1);

  const second = collector.stashNote(note, '再次编辑后的正文 #学习习惯', storage);
  assert.equal(second.replaced, true);
  assert.equal(second.items.length, 1);

  const stored = JSON.parse(storage.getItem(collector.STORAGE_KEY));
  assert.equal(stored.length, 1);
  assert.equal(stored[0].noteId, NOTE_ID);
  assert.match(stored[0].block, /再次编辑后的正文/);
  assert.doesNotMatch(stored[0].block, /首次暂存的正文/);
  assert.match(stored[0].block, /内容类型: 混合长文/);
  assert.match(stored[0].block, /【话题标签】\n#学习习惯/);

  collector.clearStash(storage);
  assert.equal(storage.getItem(collector.STORAGE_KEY), null, 'clearStash 应移除 v2 键');
  assert.equal(
    storage.getItem(collector.LEGACY_STORAGE_KEY),
    JSON.stringify(['旧版暂存正文']),
    'clearStash 不应触碰 v1 遗留数据',
  );
});

test('relative publish dates convert to absolute dates and keep location text separate', () => {
  const now = new Date('2026-09-29T12:00:00');
  assert.equal(collector.resolveRelativeDate('今天', now), '2026-09-29');
  assert.equal(collector.resolveRelativeDate('昨天', now), '2026-09-28');
  assert.equal(collector.resolveRelativeDate('前天', now), '2026-09-27');
  assert.equal(collector.resolveRelativeDate('3天前', now), '2026-09-26');
  assert.equal(collector.resolveRelativeDate('5小时前', now), '2026-09-29');
  assert.equal(collector.resolveRelativeDate('30分钟前', now), '2026-09-29');
  assert.deepEqual(collector.splitPublishDateText('昨天 广东', now), {
    dateText: '2026-09-28（昨天）',
    locationText: '广东',
  });
  assert.deepEqual(collector.splitPublishDateText('2天前 发布于上海', now), {
    dateText: '2026-09-27（2天前）',
    locationText: '上海',
  });
});

test('description keeps line breaks while spaces stay normalized per line', () => {
  const result = collector.splitDescriptionAndHashtags('第一行正文。\n   第二行还有内容  #学习方法');
  assert.equal(result.description, '第一行正文。\n第二行还有内容');
  assert.deepEqual(result.hashtags, ['#学习方法']);
});

test('hashtag extraction skips # inside words like C# but keeps spaced tags', () => {
  assert.deepEqual(collector.extractHashtags('学习 C#语言 和 #Python 编程'), ['#Python']);
  assert.deepEqual(collector.extractHashtags('#家庭教育 #学习习惯'), ['#家庭教育', '#学习习惯']);
  assert.deepEqual(collector.extractHashtags('emoji 话题 #🔥热门 不算'), []);
});

test('stash evicts the oldest entries FIFO once MAX_STASH is exceeded', () => {
  let items = [];
  for (let index = 0; index < collector.MAX_STASH; index += 1) {
    items = collector.upsertStash(items, {
      noteId: `note${index}`,
      canonicalUrl: `https://www.xiaohongshu.com/explore/note${index}`,
      block: `第${index}条`,
    }).items;
  }
  assert.equal(items.length, collector.MAX_STASH);
  assert.equal(items[0].noteId, 'note0');

  const next = collector.upsertStash(items, {
    noteId: 'noteNew',
    canonicalUrl: 'https://www.xiaohongshu.com/explore/noteNew',
    block: '新条目',
  });
  assert.equal(next.items.length, collector.MAX_STASH);
  assert.equal(next.items[0].noteId, 'note1', '最旧条目应按 FIFO 淘汰');
  assert.equal(next.items[next.items.length - 1].noteId, 'noteNew');
});

test('panel session auto-stashes unsaved edits exactly once', () => {
  const stashCalls = [];
  const note = {
    noteId: NOTE_ID,
    canonicalUrl: `https://www.xiaohongshu.com/explore/${NOTE_ID}`,
  };
  const session = collector.createPanelSession(note, '初始正文', {
    stash: (target, content) => {
      stashCalls.push({ noteId: target.noteId, content });
    },
  });

  assert.equal(session.hasUnsavedChanges(), false);
  assert.equal(session.autoStash(), false, '没有修改时不应写暂存');
  assert.equal(stashCalls.length, 0);

  session.syncFromEditor('改过的正文');
  assert.equal(session.hasUnsavedChanges(), true);
  assert.equal(session.autoStash(), true);
  assert.deepEqual(stashCalls, [{ noteId: NOTE_ID, content: '改过的正文' }]);
  assert.equal(session.hasUnsavedChanges(), false);
  assert.equal(session.autoStash(), false, '已自动暂存后不应重复写');

  session.syncFromEditor('又一次修改');
  session.markSaved();
  assert.equal(session.hasUnsavedChanges(), false, '手动暂存后 dirty 标记应复位');
});

test('notify renders an in-page toast even when GM_notification is unavailable', async () => {
  const doc = fakeDocument();
  collector.notify('已暂存到本地', doc);
  assert.equal(doc.body.children.length, 1);
  assert.equal(doc.body.children[0].textContent, '已暂存到本地');

  collector.notify('第二条消息', doc);
  assert.equal(doc.body.children.length, 1, '新 toast 应替换旧 toast');
  assert.equal(doc.body.children[0].textContent, '第二条消息');

  collector.showToast('稍候消失', doc, 5);
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(doc.body.children.length, 0, 'toast 应在超时后自动消失');
});

test('saveStash surfaces a Chinese error on the panel status and toast when storage fails', () => {
  const doc = fakeDocument();
  const status = { textContent: '' };
  doc.elementsById.set('xhs-stash-status', status);
  assert.throws(
    () => collector.saveStash([], throwingStorage('QuotaExceededError'), doc),
    /暂存失败：浏览器存储不可用/,
  );
  assert.equal(status.textContent, '暂存失败：浏览器存储不可用');
  assert.equal(doc.body.children.length, 1, '失败时应弹出页内 toast');
  assert.match(doc.body.children[0].textContent, /暂存失败/);
});

test('clearStash surfaces a Chinese error instead of failing silently', () => {
  const doc = fakeDocument();
  assert.throws(
    () => collector.clearStash(throwingStorage('SecurityError'), doc),
    /清空暂存失败：浏览器存储不可用/,
  );
  assert.equal(doc.body.children.length, 1);
});

test('copyText reports failure instead of staying silent', async () => {
  assert.throws(
    () => collector.copyText('待复制内容', { clipboard: null }),
    /复制失败：当前环境不支持自动复制/,
  );

  const messages = [];
  collector.copyText('待复制内容', {
    clipboard: {
      writeText: () => Promise.reject(new Error('denied')),
    },
    notify: (message) => messages.push(message),
  });
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.deepEqual(messages, ['复制失败：请手动复制']);
});

test('isSupportedPage gates button mounting to note detail URLs for SPA navigation', () => {
  assert.equal(collector.isSupportedPage(`https://www.xiaohongshu.com/explore/${NOTE_ID}`), true);
  assert.equal(collector.isSupportedPage('https://www.xiaohongshu.com/user/profile/demo'), false);
  assert.equal(collector.isSupportedPage('https://www.xiaohongshu.com/search_result?keyword=x'), false);
});

test('userscript metadata keeps iframe protection and the expected version', () => {
  const source = fs.readFileSync(path.join(__dirname, 'xhs-note-collector.user.js'), 'utf-8');
  assert.match(source, /@noframes/);
  assert.match(source, /@version\s+2\.1\.0/);
});

test('stash badge shows the current stash count on the float button and hides at zero', () => {
  const doc = fakeDocument();
  const buttonChildren = [];
  const button = {
    style: {},
    children: buttonChildren,
    appendChild(child) {
      child.parentNode = button;
      buttonChildren.push(child);
    },
  };
  doc.elementsById.set('xhs-extractor-float', button);
  const storage = memoryStorage({
    [collector.STORAGE_KEY]: JSON.stringify([{ key: 'a' }, { key: 'b' }, { key: 'c' }]),
  });

  collector.updateStashBadge(doc, storage);
  assert.equal(buttonChildren.length, 1);
  assert.equal(buttonChildren[0].textContent, '3');

  collector.updateStashBadge(doc, storage);
  assert.equal(buttonChildren.length, 1, '角标应复用而不是叠加');

  collector.updateStashBadge(doc, memoryStorage());
  assert.equal(buttonChildren.length, 0, '0 条时应移除角标');

  collector.updateStashBadge(doc, memoryStorage());
  assert.equal(buttonChildren.length, 0, '空暂存不应创建角标');
});

test('video cover falls back to og:image when the video element has no poster', () => {
  assert.deepEqual(
    collector.resolveVideoCoverUrl({ posterUrl: ' https://img.example/poster.jpg ', doc: null }),
    { url: 'https://img.example/poster.jpg', source: 'video:poster' },
  );
  const metaDoc = {
    querySelector: (selector) => (selector === 'meta[property="og:image"]'
      ? { getAttribute: () => 'https://img.example/og.jpg' }
      : null),
  };
  assert.deepEqual(
    collector.resolveVideoCoverUrl({ posterUrl: '', doc: metaDoc }),
    { url: 'https://img.example/og.jpg', source: 'meta:og:image' },
  );
  assert.deepEqual(
    collector.resolveVideoCoverUrl({ posterUrl: '', doc: { querySelector: () => null } }),
    { url: '', source: '' },
  );
});

test('stash status line shows the latest stash time in HH:MM', () => {
  assert.equal(collector.formatStashTime('2026-09-29T14:32:00'), '14:32');
  assert.equal(collector.formatStashTime('not-a-date'), '');
  assert.equal(collector.formatStashStatus(3, '2026-09-29T14:32:00'), '新版暂存区已有 3 条笔记，最近暂存 14:32');
  assert.equal(collector.formatStashStatus(2, ''), '新版暂存区已有 2 条笔记');
  assert.equal(collector.formatStashStatus(0, '2026-09-29T14:32:00'), '新版暂存区为空');
});

test('panel close plans auto-stash only when edits exist and a title is available', () => {
  assert.deepEqual(collector.planCloseAutoStash({ dirty: false, titleAvailable: true }), {
    shouldStash: false,
    notice: '',
  });
  assert.deepEqual(collector.planCloseAutoStash({ dirty: true, titleAvailable: true }), {
    shouldStash: true,
    notice: '已自动暂存修改',
  });
  assert.deepEqual(collector.planCloseAutoStash({ dirty: true, titleAvailable: false }), {
    shouldStash: false,
    notice: '标题为空，本次修改未暂存',
  });
});

test('missing title salvages partial material when body text or images exist', () => {
  assert.deepEqual(collector.evaluateMissingTitle({
    description: '正文还在',
    hashtags: [],
    coverUrl: '',
    bodyImageUrls: [],
  }), { salvage: true, warning: '未识别到当前笔记标题，请手动补充后再暂存' });
  assert.deepEqual(collector.evaluateMissingTitle({
    description: '',
    hashtags: ['#话题'],
    coverUrl: '',
    bodyImageUrls: [],
  }), { salvage: true, warning: '未识别到当前笔记标题，请手动补充后再暂存' });
  assert.deepEqual(collector.evaluateMissingTitle({
    description: '',
    hashtags: [],
    coverUrl: 'https://img.example/cover.jpg',
    bodyImageUrls: [],
  }), { salvage: true, warning: '未识别到当前笔记标题，请手动补充后再暂存' });
  assert.deepEqual(collector.evaluateMissingTitle({
    description: '',
    hashtags: [],
    coverUrl: '',
    bodyImageUrls: [],
  }), { salvage: false, warning: '未识别到当前笔记标题' });
});

test('export block keeps refusing empty titles so the import side never sees them', () => {
  assert.throws(
    () => collector.buildNoteBlock({
      noteId: NOTE_ID,
      canonicalUrl: `https://www.xiaohongshu.com/explore/${NOTE_ID}`,
      title: ' ',
      description: '正文还在',
      hashtags: [],
      publishDate: '',
      contentType: '普通图文',
      coverUrl: '',
      bodyImageUrls: [],
      warnings: [],
    }),
    /未识别标题/,
  );
});

test('float button sits higher above the bottom edge to avoid the back-to-top control', () => {
  assert.match(collector.FLOAT_BUTTON_STYLE, /bottom:140px/);
  assert.doesNotMatch(collector.FLOAT_BUTTON_STYLE, /bottom:100px/);
});

test('panel textarea grows with content up to 40 percent of the viewport height', () => {
  const short = { style: {}, scrollHeight: 200 };
  assert.equal(collector.autoGrowTextarea(short, 800), 200);
  assert.equal(short.style.height, '200px');
  assert.equal(short.style.overflowY, 'hidden');

  const tall = { style: {}, scrollHeight: 5000 };
  assert.equal(collector.autoGrowTextarea(tall, 800), 320);
  assert.equal(tall.style.overflowY, 'auto');

  const tiny = { style: {}, scrollHeight: 60 };
  assert.equal(collector.autoGrowTextarea(tiny, 800), 120);
});
