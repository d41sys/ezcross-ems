/**
 * Codemod: Replace arbitrary CSS values with design tokens
 *
 * This codemod replaces hardcoded pixel values with design system tokens:
 * - text-[Npx] → text-{size}
 * - rounded-[Npx] → rounded-{size}
 *
 * Usage:
 *   npx jscodeshift -t scripts/codemods/replace-arbitrary-values.js \
 *     app/ components/ --extensions=tsx,jsx --parser=tsx
 */

module.exports = function transformer(file, api) {
  const j = api.jscodeshift;
  const root = j(file.source);
  let hasChanges = false;

  // Typography mappings
  const textSizeMap = {
    '9px': '2xs',
    '10px': '2xs',
    '11px': 'xs',
    '12px': 'sm',
    '13px': 'base',
    '14px': 'lg',
    '15px': 'lg',
    '16px': 'xl',
    '18px': '2xl',
    '20px': '2xl',
    '24px': '3xl',
    '32px': '3xl',
  };

  // Border radius mappings
  const radiusMap = {
    '5px': 'sm',
    '6px': 'sm',
    '7px': 'sm',
    '8px': 'sm',
    '10px': 'md',
    '12px': 'md',
    '14px': 'lg',
    '15px': 'lg',
    '16px': 'lg',
    '18px': 'xl',
    '20px': 'xl',
    '22px': '2xl',
    '24px': '2xl',
    '26px': '2xl',
    '28px': '2xl',
    '30px': '2xl',
    '42px': 'full', // likely a pill button
  };

  function replaceInString(str) {
    let newStr = str;
    let modified = false;

    // Replace text-[Npx] with text-{size}
    Object.entries(textSizeMap).forEach(([px, size]) => {
      const regex = new RegExp(`text-\\[${px}\\]`, 'g');
      if (regex.test(newStr)) {
        newStr = newStr.replace(regex, `text-${size}`);
        modified = true;
      }
    });

    // Replace rounded-[Npx] with rounded-{size}
    Object.entries(radiusMap).forEach(([px, size]) => {
      const regex = new RegExp(`rounded-\\[${px}\\]`, 'g');
      if (regex.test(newStr)) {
        newStr = newStr.replace(regex, `rounded-${size}`);
        modified = true;
      }
    });

    return { newStr, modified };
  }

  // 1. Find all JSX string literals that contain className
  root.find(j.JSXAttribute, {
    name: { name: 'className' }
  }).forEach(path => {
    const value = path.value.value;

    if (!value || value.type !== 'StringLiteral') return;

    const result = replaceInString(value.value);
    if (result.modified) {
      value.value = result.newStr;
      hasChanges = true;
    }
  });

  // 2. Find template literals in className expressions (for cn() calls)
  root.find(j.TemplateLiteral).forEach(path => {
    const parent = path.parent;

    // Check if this is inside a className-related expression
    let isClassNameContext = false;
    let current = parent;
    while (current && !isClassNameContext) {
      if (current.value.type === 'JSXAttribute' &&
          current.value.name &&
          current.value.name.name === 'className') {
        isClassNameContext = true;
        break;
      }
      if (current.value.type === 'CallExpression' &&
          current.value.callee.name === 'cn') {
        isClassNameContext = true;
        break;
      }
      current = current.parent;
    }

    if (!isClassNameContext) return;

    path.value.quasis.forEach(quasi => {
      const result = replaceInString(quasi.value.cooked || '');
      if (result.modified) {
        quasi.value.cooked = result.newStr;
        quasi.value.raw = result.newStr;
        hasChanges = true;
      }
    });
  });

  // 3. Find all string literals (including const declarations used as classNames)
  root.find(j.Literal).forEach(path => {
    if (typeof path.value.value !== 'string') return;

    const result = replaceInString(path.value.value);
    if (result.modified) {
      path.value.value = result.newStr;
      hasChanges = true;
    }
  });

  return hasChanges ? root.toSource() : null;
};
