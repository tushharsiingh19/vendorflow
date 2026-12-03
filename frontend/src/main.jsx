import React from "react";
import { createRoot } from "react-dom/client";
import { ClerkProvider } from "@clerk/react";
import App from "./App.jsx";
import "./index.css";

const key = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY;
const app = <App />;
createRoot(document.getElementById("root")).render(key ? <ClerkProvider publishableKey={key} afterSignOutUrl="/">{app}</ClerkProvider> : app);
