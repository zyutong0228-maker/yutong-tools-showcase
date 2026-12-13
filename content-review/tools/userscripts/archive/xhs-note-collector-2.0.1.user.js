// ==UserScript==
// @name         小红书笔记提取器（复盘神器配套）
// @namespace    https://fupan.local/userscripts
// @version      2.0.1
// @description  在当前小红书笔记详情页内采集可核对材料，输出复盘神器统一分区格式
// @author       复盘神器
// @match        https://www.xiaohongshu.com/explore/*
// @match        https://www.xiaohongshu.com/discovery/item/*
// @grant        GM_setClipboard
// @grant        GM_notification
// ==/UserScript==

(function createCollector(factory) {
    'use strict';

    const api = factory();
    if (typeof module === 'object' && module.exports) {
        module.exports = api;
    }
    if (typeof window !== 'undefined' && typeof document !== 'undefined') {
        window.__FUPAN_XHS_COLLECTOR__ = api;
        api.init();
    }
})(function collectorFactory() {
    'use strict';

    const STORAGE_KEY = 'xhs_note_stash_v2';
    const LEGACY_STORAGE_KEY = 'xhs_note_stash_v1';
    const PANEL_ID = 'xhs-extractor-panel';
    const BUTTON_ID = 'xhs-extractor-float';

    const SELECTORS = Object.freeze({
        detailRoots: [
            '#noteContainer',
            '[data-note-detail]',
            '[data-testid="note-detail"]',
            '.note-detail-container',
            '.note-detail-mask .note-container',
        ],
        titles: [
            '.note-content > .title',
            '.note-content h1.title',
            '[data-note-title]',
            '.note-title',
            '#detail-title',
        ],
        descriptions: [
            '#detail-desc',
            '.note-content > .desc',
            '[data-note-description]',
            '.note-desc',
        ],
        publishDates: [
            'time[datetime]',
            '.note-content time',
            '[data-note-publish-time]',
            '.note-content > .date',
            '.note-content .date',
        ],
        regularMedia: [
            '[data-note-media="carousel"]',
            '.note-slider',
            '.swiper-container',
            '.swiper',
            '.media-container',
        ],
        longformMedia: [
            '[data-note-media="longform"]',
            '.long-note-content',
            '.long-form-content',
            '[data-long-note-content]',
        ],
        videoMedia: [
            '[data-note-media="video"]',
            '.video-container',
            '.note-video',
        ],
        structuralLongform: [
            '[data-note-kind="long-form"]',
            '.long-form-note',
            '[data-long-note]',
        ],
        structuralVideo: [
            '[data-note-kind="video"]',
            '.video-note',
            'video',
        ],
        excludedMediaAncestors: [
            '.author-card',
            '.author-info',
            '.avatar',
            '.comments',
            '.comment-list',
            '.recommend-list',
            '.recommendations',
            '.search-panel',
            '.activity-banner',
            '.activity-card',
            '.toolbar',
            'button',
            'nav',
        ],
    });

    function cleanText(value) {
        return String(value || '').replace(/\u00a0/g, ' ').replace(/[ \t]+/g, ' ').trim();
    }

    function extractStableIdentity(rawUrl) {
        try {
            const parsed = new URL(String(rawUrl || '').trim());
            const host = parsed.hostname.toLowerCase();
            if (host !== 'xiaohongshu.com' && !host.endsWith('.xiaohongshu.com')) {
                return { noteId: '', canonicalUrl: '' };
            }
            const normalizedPath = parsed.pathname.replace(/\/{2,}/g, '/').replace(/\/$/, '');
            const match = normalizedPath.match(/^\/(explore|discovery\/item)\/([a-zA-Z0-9]+)$/);
            if (!match) {
                return { noteId: '', canonicalUrl: '' };
            }
            const noteId = match[2];
            return {
                noteId,
                canonicalUrl: `https://www.xiaohongshu.com/${match[1]}/${noteId}`,
            };
        } catch (error) {
            return { noteId: '', canonicalUrl: '' };
        }
    }

    function extractHashtags(text) {
        const matches = cleanText(text).match(/[#＃][a-zA-Z0-9_\u3400-\u9fff]+/g) || [];
        return [...new Set(matches)];
    }

    function splitDescriptionAndHashtags(rawContent) {
        const text = cleanText(rawContent);
        const hashtags = extractHashtags(text);
        let description = text;
        hashtags.forEach((tag) => {
            description = description.split(tag).join(' ');
        });
        description = description.replace(/\s+/g, ' ').trim();
        return { description, hashtags };
    }

    function splitPublishDateText(rawValue) {
        const normalized = cleanText(rawValue).replace(/^编辑于\s*/, '');
        const text = normalized.replace(/^发布于\s*/, '');
        const match = text.match(/^(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:?\d{2})?)?|\d{4}年\d{1,2}月\d{1,2}日(?:\s*\d{1,2}时\d{1,2}分?(?:\d{1,2}秒)?)?|\d{1,2}[-/]\d{1,2})/);
        if (match) {
            return {
                dateText: match[1],
                locationText: text.slice(match[0].length).trim().replace(/^发布于\s*/, '').trim(),
            };
        }
        const relative = text.match(/^(今天|昨天|前天|\d+\s*(?:分钟|小时|天)前)$/);
        return relative
            ? { dateText: relative[1], locationText: '' }
            : { dateText: '', locationText: '' };
    }

    function stableImageKey(rawUrl) {
        try {
            const parsed = new URL(String(rawUrl || '').trim(), 'https://www.xiaohongshu.com');
            return `${parsed.protocol.toLowerCase()}//${parsed.host.toLowerCase()}${parsed.pathname.replace(/\/{2,}/g, '/')}`;
        } catch (error) {
            return String(rawUrl || '').trim().split(/[?#]/, 1)[0];
        }
    }

    function sanitizeMediaUrl(rawUrl) {
        try {
            const parsed = new URL(String(rawUrl || '').trim(), 'https://www.xiaohongshu.com');
            parsed.hash = '';
            [...parsed.searchParams.keys()].forEach((key) => {
                if (key.toLowerCase() === 'xsec_token' || key.toLowerCase() === 'xsec_source') {
                    parsed.searchParams.delete(key);
                }
            });
            return parsed.toString();
        } catch (error) {
            return String(rawUrl || '').trim().split('#', 1)[0];
        }
    }

    function classifyMediaCandidates(candidates) {
        const allowedRoles = new Set(['carousel', 'carousel-cover', 'longform', 'video-cover']);
        const rejectedRoles = new Set(['control', 'activity', 'recommendation', 'avatar', 'unknown']);
        const seen = new Set();
        const accepted = [];

        [...(candidates || [])]
            .sort((left, right) => Number(left.order || 0) - Number(right.order || 0))
            .forEach((candidate) => {
                const url = sanitizeMediaUrl(candidate.url);
                const role = String(candidate.role || 'unknown');
                const width = Number(candidate.width || 0);
                const height = Number(candidate.height || 0);
                if (!url || candidate.visible === false || rejectedRoles.has(role) || !allowedRoles.has(role)) {
                    return;
                }
                if ((width > 0 && width < 120) || (height > 0 && height < 120)) {
                    return;
                }
                const key = stableImageKey(url);
                if (!key || seen.has(key)) {
                    return;
                }
                seen.add(key);
                accepted.push({ ...candidate, url, role });
            });

        let coverUrl = '';
        const bodyImageUrls = [];
        accepted.forEach((candidate, index) => {
            const hasCoverEvidence = candidate.role === 'video-cover'
                || candidate.role === 'carousel-cover'
                || (candidate.role === 'carousel' && index === 0);
            if (!coverUrl && hasCoverEvidence) {
                coverUrl = candidate.url;
            } else {
                bodyImageUrls.push(candidate.url);
            }
        });
        return {
            coverUrl,
            bodyImageUrls,
            allImageUrls: coverUrl ? [coverUrl, ...bodyImageUrls] : [...bodyImageUrls],
            accepted,
        };
    }

    function detectContentType({ structureType, description }) {
        if (structureType === 'video') {
            return '视频';
        }
        if (structureType === 'longform') {
            return cleanText(description) ? '混合长文' : '纯图片长文';
        }
        if (structureType === 'regular') {
            return '普通图文';
        }
        return '待确认';
    }

    function stashIdentity(entry) {
        if (entry && cleanText(entry.noteId)) {
            return `note:${cleanText(entry.noteId)}`;
        }
        if (entry && cleanText(entry.canonicalUrl)) {
            return `url:${cleanText(entry.canonicalUrl)}`;
        }
        return '';
    }

    function upsertStash(existingItems, incoming) {
        const key = stashIdentity(incoming);
        if (!key) {
            throw new Error('未识别到稳定笔记身份，无法暂存');
        }
        const items = Array.isArray(existingItems) ? existingItems.map((item) => ({ ...item })) : [];
        const next = {
            key,
            noteId: cleanText(incoming.noteId),
            canonicalUrl: cleanText(incoming.canonicalUrl),
            block: String(incoming.block || ''),
            updatedAt: incoming.updatedAt || new Date().toISOString(),
        };
        const index = items.findIndex((item) => item.key === key || stashIdentity(item) === key);
        if (index >= 0) {
            items[index] = next;
            return { items, replaced: true };
        }
        items.push(next);
        return { items, replaced: false };
    }

    function inspectLegacyStash(rawValue) {
        try {
            const blocks = JSON.parse(rawValue || '[]');
            if (!Array.isArray(blocks)) {
                return { count: 0, blocks: [] };
            }
            return { count: blocks.length, blocks: [...blocks] };
        } catch (error) {
            return { count: 0, blocks: [] };
        }
    }

    function isElementVisible(element, minimumWidth = 0, minimumHeight = 0) {
        if (!element || element.getAttribute('aria-hidden') === 'true') {
            return false;
        }
        const view = element.ownerDocument && element.ownerDocument.defaultView;
        const style = view && view.getComputedStyle ? view.getComputedStyle(element) : null;
        if (style && (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0)) {
            return false;
        }
        const rect = element.getBoundingClientRect ? element.getBoundingClientRect() : { width: 0, height: 0 };
        const width = rect.width || Number(element.getAttribute('width') || 0);
        const height = rect.height || Number(element.getAttribute('height') || 0);
        if (minimumWidth && width < minimumWidth) {
            return false;
        }
        if (minimumHeight && height < minimumHeight) {
            return false;
        }
        return true;
    }

    function queryFirst(root, selectors) {
        for (const selector of selectors) {
            const element = root.querySelector(selector);
            if (element && isElementVisible(element)) {
                return { element, selector };
            }
        }
        return null;
    }

    function queryAllUnique(root, selectors) {
        const results = [];
        const seen = new Set();
        selectors.forEach((selector) => {
            root.querySelectorAll(selector).forEach((element) => {
                if (!seen.has(element)) {
                    seen.add(element);
                    results.push({ element, selector });
                }
            });
        });
        return results;
    }

    function queryFirstIncludingRoot(root, selectors) {
        for (const selector of selectors) {
            if (root.matches && root.matches(selector) && isElementVisible(root)) {
                return { element: root, selector };
            }
        }
        return queryFirst(root, selectors);
    }

    function scoreDetailRoot(root) {
        let score = 0;
        if (queryFirst(root, SELECTORS.titles)) score += 4;
        if (queryFirst(root, SELECTORS.descriptions)) score += 3;
        if (queryFirst(root, SELECTORS.publishDates)) score += 2;
        if (queryFirst(root, SELECTORS.regularMedia)) score += 5;
        if (queryFirst(root, SELECTORS.longformMedia)) score += 6;
        if (queryFirst(root, SELECTORS.videoMedia)) score += 6;
        if (root.querySelector('.author-card, .author-info, [data-note-author]')) score += 1;
        return score;
    }

    function findDetailRoot(doc) {
        const candidates = queryAllUnique(doc, SELECTORS.detailRoots)
            .map(({ element, selector }) => ({ element, selector, score: scoreDetailRoot(element) }))
            .filter((candidate) => isElementVisible(candidate.element, 240, 180) && candidate.score >= 9)
            .sort((left, right) => right.score - left.score);

        const scopedCandidates = candidates.filter((candidate) => !candidates.some((other) => (
            other !== candidate
            && candidate.element.contains(other.element)
            && other.score >= candidate.score
        )));

        if (scopedCandidates.length === 0) {
            return {
                root: null,
                error: '当前页面结构暂不兼容，请手动确认或更新采集助手',
                candidates: [],
            };
        }
        if (scopedCandidates.length > 1 && scopedCandidates[0].score === scopedCandidates[1].score) {
            return {
                root: null,
                error: '未能唯一定位当前笔记详情区域',
                candidates: scopedCandidates,
            };
        }
        return { root: scopedCandidates[0].element, error: '', candidates: scopedCandidates };
    }

    function readTitle(root, doc) {
        const match = queryFirst(root, SELECTORS.titles);
        if (match) {
            const title = cleanText(match.element.innerText || match.element.textContent);
            if (title) {
                return { value: title, source: `detail:${match.selector}` };
            }
        }
        const meta = doc.querySelector('meta[property="og:title"]');
        const fallback = cleanText(meta && meta.getAttribute('content'));
        return fallback
            ? { value: fallback, source: 'meta:og:title' }
            : { value: '', source: '' };
    }

    function readDescription(root) {
        const match = queryFirst(root, SELECTORS.descriptions);
        if (!match) {
            return { description: '', hashtags: [], source: '' };
        }
        const raw = cleanText(match.element.innerText || match.element.textContent);
        return { ...splitDescriptionAndHashtags(raw), source: `detail:${match.selector}` };
    }

    function readPublishDate(root) {
        const match = queryFirst(root, SELECTORS.publishDates);
        if (!match) {
            return { value: '', source: '' };
        }
        const raw = match.element.getAttribute('datetime')
            || match.element.getAttribute('data-note-publish-time')
            || match.element.innerText
            || match.element.textContent;
        const parts = splitPublishDateText(raw);
        return parts.dateText
            ? { value: parts.dateText, location: parts.locationText, source: `detail:${match.selector}` }
            : { value: '', source: '' };
    }

    function closestMatches(element, selectors, boundary) {
        let current = element;
        while (current && current !== boundary) {
            if (current.matches && selectors.some((selector) => current.matches(selector))) {
                return true;
            }
            current = current.parentElement;
        }
        return false;
    }

    function imageSource(image) {
        return cleanText(
            image.currentSrc
            || image.getAttribute('src')
            || image.getAttribute('data-src')
            || image.getAttribute('data-original')
            || '',
        );
    }

    function dimensions(element) {
        const rect = element.getBoundingClientRect ? element.getBoundingClientRect() : { width: 0, height: 0 };
        return {
            width: Number(element.naturalWidth || rect.width || element.getAttribute('width') || 0),
            height: Number(element.naturalHeight || rect.height || element.getAttribute('height') || 0),
        };
    }

    function collectImagesFromContainers(root, containers, role) {
        const candidates = [];
        let order = 0;
        containers.forEach(({ element: container, selector }) => {
            container.querySelectorAll('img').forEach((image) => {
                const size = dimensions(image);
                const excluded = closestMatches(image, SELECTORS.excludedMediaAncestors, container);
                candidates.push({
                    url: imageSource(image),
                    role: excluded ? 'unknown' : role,
                    order: order++,
                    visible: isElementVisible(image),
                    width: size.width,
                    height: size.height,
                    source: `detail:${selector}`,
                });
            });
        });
        return candidates;
    }

    function detectStructure(root) {
        const longformContainers = queryAllUnique(root, SELECTORS.longformMedia).filter(({ element }) => isElementVisible(element));
        const videoContainers = queryAllUnique(root, SELECTORS.videoMedia).filter(({ element }) => isElementVisible(element));
        const regularContainers = queryAllUnique(root, SELECTORS.regularMedia).filter(({ element }) => isElementVisible(element));
        const longformMarker = queryFirstIncludingRoot(root, SELECTORS.structuralLongform);
        const videoMarker = queryFirstIncludingRoot(root, SELECTORS.structuralVideo);

        if (longformContainers.length > 0) {
            return {
                type: 'longform',
                evidence: [
                    ...(longformMarker ? [`longform:${longformMarker.selector}`] : []),
                    ...longformContainers.map((item) => `media:${item.selector}`),
                ],
                containers: longformContainers,
            };
        }
        if (videoContainers.length > 0 || videoMarker) {
            return {
                type: 'video',
                evidence: videoContainers.length
                    ? videoContainers.map((item) => `media:${item.selector}`)
                    : [`video:${videoMarker.selector}`],
                containers: videoContainers,
            };
        }
        if (regularContainers.length > 0) {
            return {
                type: 'regular',
                evidence: regularContainers.map((item) => `media:${item.selector}`),
                containers: regularContainers,
            };
        }
        return { type: 'unknown', evidence: [], containers: [] };
    }

    function readMedia(root, structure) {
        let candidates = collectImagesFromContainers(
            root,
            structure.containers,
            structure.type === 'regular' ? 'carousel' : (structure.type === 'video' ? 'video-cover' : structure.type),
        );
        if (structure.type === 'video') {
            structure.containers.forEach(({ element: container, selector }) => {
                const video = container.querySelector('video[poster]');
                if (video) {
                    const size = dimensions(video);
                    candidates.unshift({
                        url: cleanText(video.getAttribute('poster')),
                        role: 'video-cover',
                        order: -1,
                        visible: isElementVisible(video),
                        width: size.width,
                        height: size.height,
                        source: `detail:${selector}:poster`,
                    });
                }
            });
        }
        return classifyMediaCandidates(candidates);
    }

    function extractionStatus(note) {
        const longformPending = ['纯图片长文', '混合长文'].includes(note.contentType)
            && note.bodyImageUrls.length > 0;
        return {
            title: note.title ? '已识别' : '未识别',
            description: note.description ? '已识别' : (note.hashtags.length ? '只有话题标签' : '为空'),
            publishDate: note.publishDate ? '已识别' : '未识别',
            images: note.coverUrl || note.bodyImageUrls.length ? '已识别' : '未识别',
            material: longformPending ? '长文材料待 OCR' : '页面材料已采集',
            completeness: longformPending ? '不完整' : (note.description ? '完整' : '部分完整'),
        };
    }

    function extractNote(doc = document, rawUrl = doc.location.href) {
        const identity = extractStableIdentity(rawUrl);
        const rootResult = findDetailRoot(doc);
        if (!rootResult.root) {
            return { ok: false, error: rootResult.error, warnings: [rootResult.error] };
        }

        const root = rootResult.root;
        const title = readTitle(root, doc);
        if (!title.value) {
            return { ok: false, error: '未识别到当前笔记标题', warnings: ['未识别到当前笔记标题'] };
        }
        const content = readDescription(root);
        const publishDate = readPublishDate(root);
        const structure = detectStructure(root);
        const media = readMedia(root, structure);
        const contentType = detectContentType({
            structureType: structure.type,
            description: content.description,
            imageCount: media.allImageUrls.length,
        });
        const warnings = [];
        if (!identity.noteId) warnings.push('未识别到稳定笔记身份');
        if (!publishDate.value) warnings.push('未可靠识别发布时间，请人工确认');
        if (contentType === '待确认') warnings.push('当前笔记类型待人工确认');
        if (structure.type === 'longform' && media.bodyImageUrls.length > 0) {
            warnings.push('检测到长文图片，但 OCR 尚未完成');
        }
        if (!media.coverUrl && media.bodyImageUrls.length > 0) {
            warnings.push('未获得明确封面角色，图片按正文材料保留');
        }

        const note = {
            ok: true,
            noteId: identity.noteId,
            canonicalUrl: identity.canonicalUrl,
            title: title.value,
            titleSource: title.source,
            description: content.description,
            descriptionSource: content.source,
            hashtags: content.hashtags,
            publishDate: publishDate.value,
            publishLocation: publishDate.location || '',
            publishDateSource: publishDate.source,
            contentType,
            contentTypeEvidence: structure.evidence,
            coverUrl: media.coverUrl,
            bodyImageUrls: media.bodyImageUrls,
            imageSources: media.accepted.map((item) => ({ url: item.url, role: item.role, source: item.source || '' })),
            warnings,
            confidence: identity.noteId && contentType !== '待确认' ? 'high' : 'review',
        };
        note.collectionStatus = extractionStatus(note);
        return note;
    }

    function buildNoteBlock(note) {
        if (!cleanText(note && note.title)) {
            throw new Error('未识别标题，无法生成导出文本');
        }
        const identity = extractStableIdentity(note.canonicalUrl);
        const canonicalUrl = identity.canonicalUrl || cleanText(note.canonicalUrl);
        if (!canonicalUrl) {
            throw new Error('未识别到稳定笔记身份，无法生成导出文本');
        }
        const description = cleanText(note.description);
        const hashtags = Array.isArray(note.hashtags) ? note.hashtags.filter(Boolean) : [];
        const coverUrl = cleanText(note.coverUrl);
        const bodyImageUrls = Array.isArray(note.bodyImageUrls) ? note.bodyImageUrls.filter(Boolean) : [];
        const warnings = Array.isArray(note.warnings) ? note.warnings.filter(Boolean) : [];
        const longformPending = ['纯图片长文', '混合长文'].includes(note.contentType)
            && bodyImageUrls.length > 0;
        const descriptionState = description ? '有' : (hashtags.length ? '只有话题标签' : '无');
        const lines = [
            '---笔记START---',
            `标题: ${cleanText(note.title)}`,
            `链接: ${canonicalUrl}`,
            `发布时间: ${cleanText(note.publishDate)}`,
            `内容类型: ${cleanText(note.contentType) || '待确认'}`,
            '正文:',
            '【页面描述】',
            description,
            '',
            '【话题标签】',
            hashtags.join(' '),
            '',
            '【封面 OCR】',
            '[未执行]',
            '',
            '【正文图片 OCR】',
            '[未执行]',
            '',
            '【采集状态】',
            `页面描述: ${descriptionState}`,
            `话题标签: ${hashtags.length ? '有' : '无'}`,
            ...(cleanText(note.publishLocation) ? [`发布地区: ${cleanText(note.publishLocation)}`] : []),
            `封面图: ${coverUrl ? '有' : '无'}`,
            '封面 OCR: 未执行',
            '正文图片 OCR: 未执行',
            `图片数量: ${bodyImageUrls.length + (coverUrl ? 1 : 0)}`,
            `内容完整度: ${longformPending ? '不完整' : (description ? '完整' : '部分完整')}`,
        ];
        warnings.forEach((warning) => lines.push(`提示: ${cleanText(warning)}`));
        lines.push('', coverUrl ? `封面: ${coverUrl}` : '封面:');
        bodyImageUrls.forEach((url, index) => lines.push(`图片${index + 2}: ${url}`));
        lines.push('---笔记END---');
        return lines.join('\n');
    }

    function noteWithEditedContent(note, editedContent) {
        const content = splitDescriptionAndHashtags(editedContent);
        const contentType = detectContentType({
            structureType: note.contentType === '视频'
                ? 'video'
                : (['纯图片长文', '混合长文'].includes(note.contentType) ? 'longform' : (note.contentType === '普通图文' ? 'regular' : 'unknown')),
            description: content.description,
            imageCount: note.bodyImageUrls.length + (note.coverUrl ? 1 : 0),
        });
        return {
            ...note,
            description: content.description,
            hashtags: content.hashtags,
            contentType,
        };
    }

    function readStash(storage = localStorage) {
        try {
            const parsed = JSON.parse(storage.getItem(STORAGE_KEY) || '[]');
            return Array.isArray(parsed) ? parsed : [];
        } catch (error) {
            return [];
        }
    }

    function readLegacyStash(storage = localStorage) {
        return inspectLegacyStash(storage.getItem(LEGACY_STORAGE_KEY));
    }

    function saveStash(items, storage = localStorage) {
        storage.setItem(STORAGE_KEY, JSON.stringify(items));
    }

    function stashNote(note, editedContent, storage = localStorage) {
        const exported = noteWithEditedContent(note, editedContent);
        const result = upsertStash(readStash(storage), {
            noteId: exported.noteId,
            canonicalUrl: exported.canonicalUrl,
            block: buildNoteBlock(exported),
        });
        saveStash(result.items, storage);
        return result;
    }

    function clearStash(storage = localStorage) {
        storage.removeItem(STORAGE_KEY);
    }

    function copyText(text) {
        if (typeof GM_setClipboard === 'function') {
            GM_setClipboard(text, 'text');
            return;
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text);
        }
    }

    function notify(text) {
        if (typeof GM_notification === 'function') {
            GM_notification({ title: '复盘神器采集助手', text });
        }
    }

    function escapeHtml(value) {
        return String(value || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }

    function statusRows(note) {
        const status = note.collectionStatus || extractionStatus(note);
        return [
            ['笔记类型', note.contentType],
            ['note ID', note.noteId ? '已识别' : '未识别'],
            ['标题', status.title],
            ['正文', status.description],
            ['时间', status.publishDate],
            ['图片', `${status.images}，共 ${note.bodyImageUrls.length + (note.coverUrl ? 1 : 0)} 张`],
            ['材料状态', status.material],
        ];
    }

    function showPanel(note) {
        const existing = document.getElementById(PANEL_ID);
        if (existing) existing.remove();

        const panel = document.createElement('section');
        panel.id = PANEL_ID;
        panel.style.cssText = 'position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);background:#fff;border-radius:12px;box-shadow:0 8px 32px rgba(0,0,0,.2);padding:24px;width:560px;max-width:calc(100vw - 40px);max-height:82vh;overflow:auto;z-index:99999;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;font-size:14px;line-height:1.6;color:#222;';

        const warnings = note.warnings.length
            ? `<div style="background:#fff5df;border:1px solid #f1cf83;border-radius:6px;padding:10px 12px;margin-bottom:14px;color:#6d4b00;">${note.warnings.map(escapeHtml).join('<br>')}</div>`
            : '<div style="background:#edf8f1;border:1px solid #a8d5b8;border-radius:6px;padding:10px 12px;margin-bottom:14px;color:#225b36;">当前材料未发现必须人工确认的问题</div>';
        const rows = statusRows(note)
            .map(([label, value]) => `<div><strong>${escapeHtml(label)}：</strong>${escapeHtml(value)}</div>`)
            .join('');
        const allImages = note.coverUrl ? [note.coverUrl, ...note.bodyImageUrls] : [...note.bodyImageUrls];
        const previews = allImages.length
            ? `<div style="display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 14px;">${allImages.slice(0, 8).map((url, index) => `<img src="${escapeHtml(url)}" alt="采集图片${index + 1}" style="width:68px;height:68px;object-fit:cover;border-radius:4px;border:1px solid #ddd;">`).join('')}</div>`
            : '<div style="margin:10px 0 14px;color:#777;">当前未识别到笔记媒体图片</div>';
        const legacy = readLegacyStash();
        const legacyNotice = legacy.count
            ? `<div id="xhs-legacy-notice" style="margin-top:12px;padding:10px;background:#f6f6f6;border-radius:6px;">检测到旧版暂存 ${legacy.count} 条，原数据已保留。<button id="xhs-btn-copy-legacy" style="margin-left:8px;">复制旧暂存</button></div>`
            : '';

        panel.innerHTML = `
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;border-bottom:1px solid #eee;padding-bottom:10px;">
                <h3 style="margin:0;font-size:17px;">复盘神器配套采集助手</h3>
                <button id="xhs-panel-close" style="border:0;background:transparent;font-size:22px;cursor:pointer;">×</button>
            </div>
            ${warnings}
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:4px 16px;margin-bottom:12px;">${rows}</div>
            <div><strong>标题：</strong>${escapeHtml(note.title)}</div>
            <div><strong>规范链接：</strong>${escapeHtml(note.canonicalUrl || '未识别')}</div>
            ${previews}
            <label for="xhs-panel-textarea"><strong>页面正文，可人工修正：</strong></label>
            <textarea id="xhs-panel-textarea" style="width:100%;min-height:120px;margin-top:6px;padding:10px;border:1px solid #ccc;border-radius:6px;resize:vertical;box-sizing:border-box;"></textarea>
            <div style="display:flex;gap:10px;margin-top:14px;">
                <button id="xhs-btn-stash" style="flex:1;padding:10px;background:#ff2442;color:#fff;border:0;border-radius:6px;cursor:pointer;">暂存</button>
                <button id="xhs-btn-copy" style="flex:1;padding:10px;background:#333;color:#fff;border:0;border-radius:6px;cursor:pointer;">复制本篇</button>
            </div>
            <div style="display:flex;gap:10px;margin-top:10px;">
                <button id="xhs-btn-copy-all" style="flex:1;padding:8px;border:1px solid #ccc;border-radius:6px;cursor:pointer;">复制全部暂存</button>
                <button id="xhs-btn-clear" style="flex:1;padding:8px;border:1px solid #ccc;border-radius:6px;cursor:pointer;">清空暂存</button>
            </div>
            <div id="xhs-stash-status" style="margin-top:10px;color:#666;text-align:center;"></div>
            ${legacyNotice}
        `;
        document.body.appendChild(panel);
        const editor = panel.querySelector('#xhs-panel-textarea');
        editor.value = [note.description, note.hashtags.join(' ')].filter(Boolean).join(' ');

        const updateStatus = () => {
            const count = readStash().length;
            panel.querySelector('#xhs-stash-status').textContent = count ? `新版暂存区已有 ${count} 条笔记` : '新版暂存区为空';
        };
        panel.querySelector('#xhs-panel-close').addEventListener('click', () => panel.remove());
        panel.querySelector('#xhs-btn-stash').addEventListener('click', () => {
            try {
                const result = stashNote(note, editor.value);
                updateStatus();
                notify(result.replaced ? '已按稳定身份替换原暂存' : '已暂存到本地');
            } catch (error) {
                notify(error.message);
            }
        });
        panel.querySelector('#xhs-btn-copy').addEventListener('click', () => {
            try {
                copyText(buildNoteBlock(noteWithEditedContent(note, editor.value)));
                notify('已复制本篇');
            } catch (error) {
                notify(error.message);
            }
        });
        panel.querySelector('#xhs-btn-copy-all').addEventListener('click', () => {
            const items = readStash();
            if (!items.length) {
                notify('新版暂存区为空');
                return;
            }
            copyText(items.map((item) => item.block).join('\n\n'));
            notify(`已复制 ${items.length} 条新版暂存`);
        });
        panel.querySelector('#xhs-btn-clear').addEventListener('click', () => {
            if (window.confirm('确定清空新版暂存区吗？旧版暂存不会受到影响。')) {
                clearStash();
                updateStatus();
                notify('新版暂存区已清空');
            }
        });
        const copyLegacyButton = panel.querySelector('#xhs-btn-copy-legacy');
        if (copyLegacyButton) {
            copyLegacyButton.addEventListener('click', () => {
                copyText(readLegacyStash().blocks.join('\n\n'));
                notify('已复制旧版暂存，原数据保持不变');
            });
        }
        updateStatus();
    }

    function createFloatButton() {
        if (document.getElementById(BUTTON_ID)) return;
        const button = document.createElement('button');
        button.id = BUTTON_ID;
        button.textContent = '采集当前笔记';
        button.style.cssText = 'position:fixed;right:20px;bottom:100px;z-index:99998;background:#ff2442;color:#fff;border:0;border-radius:24px;padding:12px 20px;font-size:14px;font-weight:600;cursor:pointer;box-shadow:0 4px 16px rgba(255,36,66,.35);';
        button.addEventListener('click', () => {
            const note = extractNote(document, location.href);
            if (!note.ok) {
                notify(note.error || '当前页面结构可能已更新');
                return;
            }
            showPanel(note);
        });
        document.body.appendChild(button);
    }

    function isSupportedPage(rawUrl) {
        return Boolean(extractStableIdentity(rawUrl).noteId);
    }

    function init() {
        if (!isSupportedPage(location.href)) return;
        const mount = () => createFloatButton();
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', mount, { once: true });
        } else {
            mount();
        }
        let lastUrl = location.href;
        window.setInterval(() => {
            if (location.href === lastUrl) return;
            lastUrl = location.href;
            const panel = document.getElementById(PANEL_ID);
            const button = document.getElementById(BUTTON_ID);
            if (panel) panel.remove();
            if (button) button.remove();
            if (isSupportedPage(location.href)) {
                window.setTimeout(mount, 1000);
            }
        }, 1000);
    }

    return Object.freeze({
        SELECTORS,
        STORAGE_KEY,
        LEGACY_STORAGE_KEY,
        extractStableIdentity,
        splitDescriptionAndHashtags,
        splitPublishDateText,
        stableImageKey,
        sanitizeMediaUrl,
        classifyMediaCandidates,
        detectContentType,
        upsertStash,
        inspectLegacyStash,
        findDetailRoot,
        extractNote,
        buildNoteBlock,
        noteWithEditedContent,
        init,
    });
});
