import React from "react";

export function Section({ children, className = "", id, title, subtitle }) {
  return (
    <section id={id} className={`py-12 md:py-16 px-4 sm:px-6 ${className}`}>
      <div className="max-w-6xl mx-auto">
        {(title || subtitle) && (
          <div className="mb-8 text-center">
            {title && <h2 className="text-2xl sm:text-3xl font-bold text-white">{title}</h2>}
            {subtitle && <p className="mt-2 text-slate-400 max-w-2xl mx-auto">{subtitle}</p>}
          </div>
        )}
        {children}
      </div>
    </section>
  );
}

export default Section;
