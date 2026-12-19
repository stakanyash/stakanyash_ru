/* Small pure helpers shared by the public app and CMS pages.
 * Public release lists are sorted by the API. The client-side ordering helper
 * is still needed by the CMS editor and legacy release manifest overrides. */
(() => {
  'use strict';

  const RELEASE_SORT_MODES = ['version', 'date', 'manual'];

  const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, character => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[character]));

  const normalizeReleaseSortMode = value => {
    const mode = String(value || '').trim().toLowerCase();
    return RELEASE_SORT_MODES.includes(mode) ? mode : 'version';
  };

  const releaseSortMode = project => normalizeReleaseSortMode(project && project.release_sort);

  const releaseVersionText = value => {
    let text = String(value ?? '').trim();
    if (/^[vV](?=\d)/.test(text)) text = text.slice(1);
    return text.split('+')[0];
  };

  const releaseVersionParts = value => {
    const text = releaseVersionText(value);
    const dash = text.indexOf('-');
    if (dash > 0 && /\d/.test(text.slice(0, dash))) return [text.slice(0, dash), text.slice(dash + 1)];
    const match = /^(\S*\d\S*)\s+(.+)$/.exec(text);
    return match ? [match[1], match[2]] : [text, ''];
  };

  const versionTokens = text => {
    const tokens = [];
    const matcher = /\d+|[^\d]+/g;
    let match;
    while ((match = matcher.exec(String(text || '')))) {
      tokens.push(/^\d+$/.test(match[0]) ? [0, Number(match[0])] : [1, match[0].toLowerCase()]);
    }
    return tokens;
  };

  const compareVersionTokens = (left, right) => {
    const length = Math.max(left.length, right.length);
    for (let index = 0; index < length; index += 1) {
      if (index >= left.length) return -1;
      if (index >= right.length) return 1;
      const leftToken = left[index];
      const rightToken = right[index];
      if (leftToken[0] !== rightToken[0]) return leftToken[0] < rightToken[0] ? -1 : 1;
      if (leftToken[1] !== rightToken[1]) return leftToken[1] < rightToken[1] ? -1 : 1;
    }
    return 0;
  };

  const compareReleaseVersions = (left, right) => {
    const leftText = releaseVersionText(left);
    const rightText = releaseVersionText(right);
    const [leftCore, leftPre] = releaseVersionParts(left);
    const [rightCore, rightPre] = releaseVersionParts(right);
    const core = compareVersionTokens(versionTokens(leftCore), versionTokens(rightCore));
    if (core) return core;
    if (leftPre === rightPre) return 0;
    if (!leftPre) return 1;
    if (!rightPre) return -1;
    return compareVersionTokens(versionTokens(leftPre), versionTokens(rightPre));
  };

  const parseReleaseDateParts = value => {
    const text = String(value ?? '').trim();
    if (!text) return null;
    let match;
    let y;
    let mo;
    let day;
    if ((match = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:$|[T ].*)$/.exec(text))) {
      y = Number(match[1]); mo = Number(match[2]); day = Number(match[3]);
    } else if ((match = /^(\d{1,2})[.\/-](\d{1,2})[.\/-](\d{4})$/.exec(text))) {
      day = Number(match[1]); mo = Number(match[2]); y = Number(match[3]);
    } else if ((match = /^(\d{4})[.\/](\d{1,2})[.\/](\d{1,2})$/.exec(text))) {
      y = Number(match[1]); mo = Number(match[2]); day = Number(match[3]);
    } else if ((match = /^(\d{4})-(\d{1,2})$/.exec(text))) {
      y = Number(match[1]); mo = Number(match[2]); day = 1;
    } else if ((match = /^(\d{4})$/.exec(text))) {
      y = Number(match[1]); mo = 1; day = 1;
    } else {
      return null;
    }
    if (mo < 1 || mo > 12 || day < 1 || day > 31) return null;
    const date = new Date(Date.UTC(y, mo - 1, day));
    if (date.getUTCFullYear() !== y || date.getUTCMonth() !== mo - 1 || date.getUTCDate() !== day) return null;
    return {y, mo, day, timestamp: date.getTime()};
  };

  const toDateInputValue = value => {
    const parts = parseReleaseDateParts(value);
    return parts
      ? `${String(parts.y).padStart(4, '0')}-${String(parts.mo).padStart(2, '0')}-${String(parts.day).padStart(2, '0')}`
      : '';
  };

  const releaseOrderValue = (item, index) => {
    const value = item && item.order;
    if (value === '' || value === null || value === undefined || typeof value === 'boolean') return index;
    const order = Number(value);
    return Number.isFinite(order) ? order : index;
  };

  const sortReleasesForDisplay = (items, mode) => {
    const indexed = (Array.isArray(items) ? items : []).map((item, index) => ({item, index}));
    const normalizedMode = normalizeReleaseSortMode(mode);
    if (normalizedMode === 'manual') {
      indexed.sort((left, right) =>
        releaseOrderValue(left.item, left.index) - releaseOrderValue(right.item, right.index) ||
        left.index - right.index);
      return indexed.map(entry => entry.item);
    }
    indexed.sort((left, right) => {
      if (normalizedMode === 'date') {
        const leftDate = parseReleaseDateParts(left.item && left.item.date);
        const rightDate = parseReleaseDateParts(right.item && right.item.date);
        const leftTime = leftDate ? leftDate.timestamp : null;
        const rightTime = rightDate ? rightDate.timestamp : null;
        if (leftTime === null && rightTime === null) return left.index - right.index;
        if (leftTime === null) return 1;
        if (rightTime === null) return -1;
        if (leftTime !== rightTime) return leftTime > rightTime ? -1 : 1;
        return left.index - right.index;
      }
      const leftVersion = left.item && left.item.version;
      const rightVersion = right.item && right.item.version;
      const leftRank = /^\d/.test(releaseVersionText(leftVersion)) ? 0 : 1;
      const rightRank = /^\d/.test(releaseVersionText(rightVersion)) ? 0 : 1;
      if (leftRank !== rightRank) return leftRank - rightRank;
      const result = compareReleaseVersions(leftVersion, rightVersion);
      return result ? -result : left.index - right.index;
    });
    return indexed.map(entry => entry.item);
  };

  const projectOrderValue = project => {
    if (project.category_rank !== null && project.category_rank !== undefined) {
      const value = Number(project.category_rank);
      if (Number.isFinite(value)) return value;
    }
    if (project.rank !== null && project.rank !== undefined) {
      const value = Number(project.rank);
      if (Number.isFinite(value)) return value;
    }
    return 1_000_000;
  };

  const compareProjects = (left, right) => {
    return projectOrderValue(left) - projectOrderValue(right) ||
      String(left.id).localeCompare(String(right.id));
  };

  const formatDateTime = (value, empty = '') => {
    if (!value) return empty;
    const date = new Date(value);
    return Number.isNaN(date.getTime())
      ? String(value)
      : date.toLocaleString('ru-RU', {
          year: 'numeric', month: '2-digit', day: '2-digit',
          hour: '2-digit', minute: '2-digit',
        });
  };

  window.CmsUtils = {
    escapeHtml,
    normalizeReleaseSortMode,
    releaseSortMode,
    sortReleasesForDisplay,
    toDateInputValue,
    compareProjects,
    projectOrderValue,
    formatDateTime,
  };
})();
