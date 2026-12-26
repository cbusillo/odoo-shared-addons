export const PASS_KEY = "environment_banner.review_pass";

export function urlOnOrigin(value, origin, allowRelative = true) {
    if (!value || value.trimStart().startsWith("//") || /[\\\u0000-\u001f\u007f]/.test(value)) {
        return null;
    }
    try {
        const base = new URL(origin);
        const url = new URL(value, allowRelative ? base : undefined);
        if (
            url.protocol === base.protocol &&
            url.origin === base.origin &&
            !url.username &&
            !url.password
        ) {
            return url.href;
        }
    } catch {
        return null;
    }
    return null;
}

export function reviewStorage(key, value) {
    try {
        if (value === null) {
            window.localStorage.removeItem(key);
        } else if (value !== undefined) {
            window.localStorage.setItem(key, value);
        } else {
            return window.localStorage.getItem(key);
        }
    } catch {
        return null;
    }
}
