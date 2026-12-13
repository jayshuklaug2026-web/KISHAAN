import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/features/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        kishaan: {
          green: "#166534",
          leaf: "#15803d",
          earth: "#78350f",
          sand: "#fefce8",
          industrial: "#1e3a8a",
          steel: "#0f172a",
        },
      },
    },
  },
  plugins: [],
};

export default config;
