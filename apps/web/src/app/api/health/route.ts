import { NextResponse } from "next/server";

export function GET() {
  return NextResponse.json(
    {
      status: "ok",
      service: "kishaan-web",
      tagline: "Green India, Clean India.",
    },
    { status: 200 },
  );
}
